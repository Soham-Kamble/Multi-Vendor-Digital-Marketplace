import logging

import razorpay
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from requests.exceptions import RequestException

from .models import OrderDetail, Product


logger = logging.getLogger(__name__)


class GatewayUnavailable(Exception):
    pass


class GatewayAmountLimit(GatewayUnavailable):
    pass


class PaymentConflict(Exception):
    pass


class PaymentPending(Exception):
    pass


def gateway_client():
    if not settings.RAZOR_KEY_ID or not settings.RAZOR_SECRET_KEY:
        raise GatewayUnavailable
    return razorpay.Client(auth=(settings.RAZOR_KEY_ID, settings.RAZOR_SECRET_KEY))


def gateway_request(request, *args):
    try:
        return request(*args, timeout=8)
    except razorpay.errors.BadRequestError as exc:
        if "amount exceeds maximum amount allowed" in str(exc).casefold():
            logger.warning("Razorpay rejected an amount above the gateway limit")
            raise GatewayAmountLimit from exc
        logger.warning("Razorpay rejected a gateway request")
        raise GatewayUnavailable from exc
    except (
        ValueError, RequestException,
        razorpay.errors.GatewayError, razorpay.errors.ServerError,
    ) as exc:
        # Gateway exceptions may contain sensitive payment details.
        logger.warning("Razorpay request failed (%s)", type(exc).__name__)
        raise GatewayUnavailable from exc


def find_gateway_order(order_id):
    try:
        return OrderDetail.objects.get(razor_order_id=order_id)
    except OrderDetail.MultipleObjectsReturned as exc:
        logger.error("Multiple marketplace orders share a gateway order reference")
        raise PaymentConflict from exc


def create_gateway_order(product, buyer):
    amount_paise = int(product.price * 100)
    download_id = product.download_versions.order_by("-pk").values_list("pk", flat=True).first()
    gateway_order = gateway_request(
        gateway_client().order.create, {"amount": amount_paise, "currency": "INR"}
    )
    if (
        not isinstance(gateway_order, dict)
        or not isinstance(gateway_order.get("id"), str)
        or not gateway_order["id"].startswith("order_")
        or len(gateway_order["id"]) > 200
        or gateway_order.get("amount") != amount_paise
        or gateway_order.get("currency") != "INR"
    ):
        raise GatewayUnavailable

    return OrderDetail.objects.create(
        buyer=buyer,
        customer_email=buyer.email,
        product=product,
        download_asset_id=download_id,
        product_name_at_checkout=product.name,
        amount=product.price,
        razor_order_id=gateway_order["id"],
    )


def reconcile_checkout_order(order):
    if order.has_paid:
        return True

    result = gateway_request(gateway_client().order.payments, order.razor_order_id)
    payments = result.get("items") if isinstance(result, dict) else None
    if not isinstance(payments, list) or any(not isinstance(item, dict) for item in payments):
        raise GatewayUnavailable
    captures = [item for item in payments if item.get("status") == "captured"]
    if not captures:
        return False
    if len(captures) != 1:
        raise PaymentConflict

    finalize_captured_payment(order, captures[0])
    return True


def confirm_checkout_payment(data):
    payment_id = data.get("razorpay_payment_id")
    order_id = data.get("razorpay_order_id")
    signature = data.get("razorpay_signature")
    if not all(isinstance(value, str) and 0 < len(value) <= 200 for value in (
        order_id, payment_id, signature
    )):
        raise ValueError("Missing payment verification details")

    order = find_gateway_order(order_id)
    client = gateway_client()
    client.utility.verify_payment_signature({
        "razorpay_order_id": order.razor_order_id,
        "razorpay_payment_id": payment_id,
        "razorpay_signature": signature,
    })
    if order.has_paid:
        if order.razor_payment_id != payment_id:
            raise PaymentConflict
        return order

    payment = gateway_request(client.payment.fetch, payment_id)
    if not isinstance(payment, dict) or payment.get("id") != payment_id:
        raise PaymentConflict
    finalize_captured_payment(order, payment)
    return order


def finalize_captured_payment(order, payment):
    payment_id = payment.get("id")
    if (
        not isinstance(payment_id, str)
        or not payment_id.startswith("pay_")
        or len(payment_id) > 200
        or payment.get("order_id") != order.razor_order_id
        or type(payment.get("amount")) is not int
        or payment["amount"] != int(order.amount * 100)
        or payment.get("currency") != "INR"
    ):
        raise PaymentConflict
    if payment.get("status") != "captured":
        raise PaymentPending

    confirmed_at = timezone.now()
    with transaction.atomic():
        updated = OrderDetail.objects.filter(pk=order.pk, has_paid=False).update(
            razor_payment_id=payment_id,
            status=OrderDetail.Status.PAID,
            has_paid=True,
            updated_on=confirmed_at,
            paid_at=confirmed_at,
        )
        if updated:
            Product.objects.filter(pk=order.product_id).update(
                total_sales_amount=F("total_sales_amount") + order.amount,
                total_sales=F("total_sales") + 1,
            )
        else:
            order.refresh_from_db(fields=["razor_payment_id"])
            if order.razor_payment_id != payment_id:
                raise PaymentConflict
