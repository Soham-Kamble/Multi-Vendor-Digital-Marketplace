import hashlib
import hmac
import json

import razorpay
from cloudinary.exceptions import Error as CloudinaryError
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import F
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_safe
from .forms import ProductForm, UserRegistrationForm
from .listings import save_listing
from .models import OrderDetail, Product
from .payments import (
    GatewayAmountLimit,
    GatewayUnavailable,
    PaymentConflict,
    PaymentPending,
    confirm_checkout_payment,
    create_gateway_order,
    finalize_captured_payment,
    find_gateway_order,
    reconcile_checkout_order,
)
from .receipts import receipt_pdf
from .reporting import buyer_orders, seller_sales
from .catalog import PRODUCT_SORTS, public_catalog


PAYMENT_CONFIRMATION_SALT = "marketplace.payment-confirmation"
PRODUCT_DOWNLOAD_SALT = "marketplace.product-download"
PRODUCT_DOWNLOAD_MAX_AGE = 300


@never_cache
def form_verification_failed(request, reason=""):
    route = request.resolver_match
    is_order = bool(route and route.url_name == "check_order_payment")
    retry_url = reverse("order_detail", kwargs=route.kwargs) if is_order else reverse("index")
    return render(request, "myapp/form_verification_failed.html", {
        "retry_url": retry_url,
        "is_order": is_order,
    }, status=403)


def index(request):
    sort = request.GET.get("sort", "")
    active_sort = sort if sort in PRODUCT_SORTS else "newest"
    products, query = public_catalog(request.GET.get("q", ""), active_sort)
    page = Paginator(products, 3).get_page(request.GET.get("page"))
    return render(request, "myapp/index.html", {"page_obj": page, "query": query, "active_sort": active_sort})


def detail(request, id):
    product = get_object_or_404(Product.objects.select_related("seller"), id=id, is_active=True)
    publishable_key = settings.RAZOR_KEY_ID if settings.RAZOR_SECRET_KEY else None
    return render(request, "myapp/detail.html", {
        "product": product,
        "razor_publishable_key": publishable_key,
        "razorpay_test_mode": (publishable_key or "").startswith("rzp_test_"),
    })


@require_POST
def create_checkout_session(request, id):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Sign in to check out."}, status=401)
    if not request.user.email:
        return JsonResponse({"error": "Your account needs an email address to check out."}, status=400)

    product = get_object_or_404(Product, id=id, is_active=True)
    if product.seller_id == request.user.pk:
        return JsonResponse({"error": "You cannot purchase your own listing."}, status=400)
    if product.price < 1:
        return JsonResponse({"error": "This listing needs an updated price."}, status=409)

    try:
        order = create_gateway_order(product, request.user)
    except GatewayAmountLimit:
        return JsonResponse({
            "error": "This price exceeds the payment provider’s order limit. Contact the seller.",
        }, status=422)
    except GatewayUnavailable:
        return JsonResponse({"error": "Checkout is temporarily unavailable."}, status=503)

    return JsonResponse({
        "order_id": order.razor_order_id,
        "close_checkout_url": reverse("close_checkout", args=[order.pk]),
        "amount": int(order.amount * 100),
        "currency": "INR",
        "callback_url": request.build_absolute_uri(reverse("payment_handler")),
    })


def payment_confirmation_url(order):
    token = signing.dumps(order.pk, salt=PAYMENT_CONFIRMATION_SALT)
    return reverse("success", query={"confirmation": token})


@csrf_exempt
@require_POST
def verify_payment(request):
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError("Expected a payment object")
        order = confirm_checkout_payment(data)
    except (ValueError, razorpay.errors.SignatureVerificationError):
        return JsonResponse({"status": "Payment Verification Failed"}, status=400)
    except OrderDetail.DoesNotExist:
        return JsonResponse({"status": "Order not found"}, status=404)
    except PaymentConflict:
        return JsonResponse({"status": "Payment details conflict with the order"}, status=409)
    except PaymentPending:
        return JsonResponse({"status": "Payment Pending"}, status=202)
    except GatewayUnavailable:
        return JsonResponse({"status": "Payment confirmation unavailable"}, status=503)

    return JsonResponse({
        "status": "Payment Verified",
        "order_id": order.pk,
        "razorpay_order_id": order.razor_order_id,
        "confirmation_url": payment_confirmation_url(order),
    })


@csrf_exempt
@require_POST
def payment_handler(request):
    try:
        order = confirm_checkout_payment(request.POST)
    except PaymentPending:
        return redirect("payment_pending")
    except GatewayUnavailable:
        return redirect("payment_pending")
    except (ValueError, razorpay.errors.SignatureVerificationError, PaymentConflict, OrderDetail.DoesNotExist):
        return redirect("failed")

    return redirect(payment_confirmation_url(order))


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    secret = settings.RAZOR_WEBHOOK_SECRET
    if not secret:
        return HttpResponse(status=503)

    signature = request.headers.get("X-Razorpay-Signature", "")
    expected = hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        return HttpResponse(status=400)

    try:
        event = json.loads(request.body)
        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
            return HttpResponse(status=400)
        if event["event"] != "payment.captured":
            return HttpResponse(status=204)
        payment = event["payload"]["payment"]["entity"]
        order_id = payment["order_id"]
        if not isinstance(order_id, str) or not order_id:
            return HttpResponse(status=400)
    except (ValueError, KeyError, TypeError):
        return HttpResponse(status=400)

    try:
        order = find_gateway_order(order_id)
        finalize_captured_payment(order, payment)
    except OrderDetail.DoesNotExist:
        # A Razorpay account can be shared with other applications.
        return HttpResponse(status=204)
    except (PaymentConflict, PaymentPending):
        return HttpResponse(status=409)
    return HttpResponse(status=204)


@require_safe
@never_cache
def payment_success_view(request):
    token = request.GET.get("confirmation")
    try:
        order_id = signing.loads(token, salt=PAYMENT_CONFIRMATION_SALT, max_age=600) if token else None
    except signing.BadSignature:
        return redirect("failed")

    if order_id is not None:
        order = get_object_or_404(OrderDetail.objects.select_related("product"), pk=order_id, has_paid=True)
    elif request.user.is_authenticated:
        order = buyer_orders(request.user).first()
    else:
        order = None

    if order is None:
        return redirect("failed")

    response = render(request, "myapp/payment_success.html", {"order": order})
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@require_safe
def payment_pending_view(request):
    return render(request, "myapp/payment_pending.html")


def payment_failed_view(request):
    return render(request, "myapp/failed.html", {
        "error": request.GET.get("error", "Payment failed or cancelled."),
    })


@login_required
def create_product(request):
    product_form = ProductForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
    )
    if request.method == "POST" and product_form.is_valid():
        try:
            save_listing(product_form, request.user)
        except CloudinaryError:
            product_form.add_error("image", "Image upload is temporarily unavailable.")
        except OSError:
            product_form.add_error("download", "Product file storage is temporarily unavailable.")
        else:
            return redirect("dashboard")
    return render(request, "myapp/create_product.html", {"product_form": product_form})


@login_required
def product_edit(request, id):
    product = get_object_or_404(Product, id=id, seller=request.user)
    product_form = ProductForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        instance=product,
    )
    if request.method == "POST" and product_form.is_valid():
        try:
            save_listing(product_form, request.user)
        except CloudinaryError:
            product_form.add_error("image", "Image upload is temporarily unavailable.")
        except OSError:
            product_form.add_error("download", "Product file storage is temporarily unavailable.")
        else:
            return redirect("dashboard")
    return render(request, "myapp/product_edit.html", {"product_form": product_form, "product": product})


@login_required
def product_delete(request, id):
    product = get_object_or_404(Product, id=id, seller=request.user, is_active=True)
    if request.method == "POST":
        Product.objects.filter(pk=product.pk).update(is_active=False)
        messages.success(request, f"'{product.name}' was archived.")
        return redirect("dashboard")
    return render(request, "myapp/delete.html", {"product": product})


@login_required
@require_POST
def product_restore(request, id):
    product = get_object_or_404(Product, id=id, seller=request.user, is_active=False)
    if product.price < 1:
        messages.error(request, "Update the listing price to at least INR 1.00 before restoring it.")
        return redirect("editproduct", id=product.pk)
    Product.objects.filter(pk=product.pk).update(is_active=True)
    messages.success(request, f"'{product.name}' was restored.")
    return redirect("dashboard")


@login_required
def dashboard(request):
    products = Product.objects.filter(seller=request.user).order_by("-id")
    page = Paginator(products, 3).get_page(request.GET.get("page"))
    return render(request, "myapp/dashboard.html", {"page_obj": page})


def register(request):
    user_form = UserRegistrationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and user_form.is_valid():
        user_form.save()
        messages.success(request, "Account created successfully. Please sign in.")
        return redirect("login")
    return render(request, "myapp/register.html", {"user_form": user_form})


def invalid(request):
    return render(request, "myapp/invalid.html")


@login_required
@require_safe
@never_cache
def my_purchases(request):
    orders = buyer_orders(request.user, paid_only=False)
    page_obj = Paginator(orders, 12).get_page(request.GET.get("page"))
    return render(request, "myapp/purchases.html", {"page_obj": page_obj})


def download_claim(order):
    return [order.pk, order.buyer_id, order.download_asset_id]


@login_required
@require_safe
@never_cache
def order_detail(request, order_id):
    orders = buyer_orders(request.user, paid_only=False).select_related("download_asset")
    order = get_object_or_404(orders, pk=order_id)
    is_paid = order.has_paid and order.status == OrderDetail.Status.PAID
    download_url = None
    if is_paid and order.download_asset_id and order.download_asset.product_id == order.product_id:
        token = signing.dumps(download_claim(order), salt=PRODUCT_DOWNLOAD_SALT)
        download_url = reverse("download_product", args=[order.pk], query={"token": token})
    response = render(request, "myapp/order_detail.html", {
        "order": order, "is_paid": is_paid, "download_url": download_url,
    })
    # Same-origin form submissions need their origin or referrer for Django's CSRF check.
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@login_required
@require_POST
def close_checkout(request, order_id):
    order = get_object_or_404(OrderDetail.objects.only("pk"), buyer=request.user, pk=order_id)
    # Closing the browser window is a UI event. A later capture can still mark the order paid.
    OrderDetail.objects.filter(
        pk=order.pk, status=OrderDetail.Status.PENDING, has_paid=False, checkout_closed_at__isnull=True,
    ).update(checkout_closed_at=timezone.now())
    if request.POST.get("return_to_order") == "1":
        return redirect("order_detail", order_id=order.pk)
    return HttpResponse(status=204)


@login_required
@require_POST
def check_order_payment(request, order_id):
    order = get_object_or_404(buyer_orders(request.user, paid_only=False), pk=order_id)
    if order.has_paid:
        return redirect("order_detail", order_id=order.pk)
    if not cache.add(f"marketplace:payment-check:{order.pk}", True, timeout=10):
        messages.info(request, "Please wait a few seconds before checking again.")
        return redirect("order_detail", order_id=order.pk)
    try:
        if reconcile_checkout_order(order):
            messages.success(request, "Payment confirmed.")
        else:
            messages.info(request, "Razorpay has not confirmed a payment for this order yet.")
    except GatewayUnavailable:
        messages.error(request, "Razorpay is temporarily unavailable. Try checking this order later.")
    except PaymentConflict:
        messages.error(request, "The payment details could not be matched to this order.")
    return redirect("order_detail", order_id=order.pk)


@login_required
@require_safe
@never_cache
def download_product(request, order_id):
    orders = buyer_orders(request.user).select_related("download_asset")
    order = get_object_or_404(orders, pk=order_id, download_asset__product_id=F("product_id"))
    try:
        claim = signing.loads(
            request.GET.get("token", ""), salt=PRODUCT_DOWNLOAD_SALT, max_age=PRODUCT_DOWNLOAD_MAX_AGE
        )
    except signing.BadSignature as exc:
        raise Http404("Open the order again for a fresh download link.") from exc
    if claim != download_claim(order):
        raise Http404
    asset = order.download_asset
    try:
        file = asset.file.open("rb")
    except FileNotFoundError as exc:
        raise Http404("This product file is unavailable.") from exc
    except OSError:
        return HttpResponse("Product file storage is temporarily unavailable.", status=503)
    response = FileResponse(
        file, as_attachment=True, filename=asset.original_name, content_type="application/octet-stream"
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.method == "HEAD":
        file.close()
        response.streaming_content = ()
    return response


@login_required
def sales(request):
    report = seller_sales(request.user)
    report["daily_peak"] = max((day["sum"] for day in report["daily_sales_sums"]), default=0)
    report["product_peak"] = max((listing["sum"] for listing in report["product_sales_sums"]), default=0)
    return render(request, "myapp/sales.html", report)


@login_required
@require_safe
@never_cache
def download_receipt(request, order_id):
    order = get_object_or_404(buyer_orders(request.user), pk=order_id)
    return FileResponse(receipt_pdf(order), as_attachment=True, filename=f"receipt-{order.pk}.pdf")
