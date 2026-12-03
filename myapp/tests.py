import hashlib
import hmac
from unittest.mock import patch

from requests.exceptions import Timeout

from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import OrderDetail, Product


@override_settings(RAZOR_KEY_ID="test-key", RAZOR_SECRET_KEY="test-payment-secret")
class CheckoutConfirmationTests(TestCase):
    def setUp(self):
        fetch = patch("razorpay.resources.payment.Payment.fetch", side_effect=self.captured_payment)
        self.fetch_payment = fetch.start()
        self.addCleanup(fetch.stop)

    def captured_payment(self, payment_id, **kwargs):
        return {
            "id": payment_id, "order_id": self.order.razor_order_id,
            "amount": 12000, "currency": "INR", "status": "captured",
        }

    @classmethod
    def setUpTestData(cls):
        seller = get_user_model().objects.create_user(username="seller")
        cls.product = Product.objects.create(
            seller=seller, name="Design kit", description="Example listing", price=120
        )
        cls.order = OrderDetail.objects.create(
            product=cls.product,
            customer_email="buyer@example.com",
            razor_order_id="order_test",
            amount=120,
        )

    def payment_details(self, payment_id="pay_test"):
        message = f"{self.order.razor_order_id}|{payment_id}".encode()
        signature = hmac.new(b"test-payment-secret", message, hashlib.sha256).hexdigest()
        return {
            "razorpay_order_id": self.order.razor_order_id,
            "razorpay_payment_id": payment_id,
            "razorpay_signature": signature,
        }

    def post_verification(self, data):
        return self.client.post(reverse("verify_payment"), data, content_type="application/json")

    def assert_sales(self, count, amount):
        self.product.refresh_from_db()
        self.assertEqual(self.product.total_sales, count)
        self.assertEqual(self.product.total_sales_amount, amount)

    def test_json_confirmation_is_safe_to_retry(self):
        data = self.payment_details()
        for _ in range(2):
            response = self.post_verification(data)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["order_id"], self.order.pk)

        self.order.refresh_from_db()
        self.assertTrue(self.order.has_paid)
        self.assertEqual(self.order.status, "PAID")
        self.assertEqual(self.order.razor_payment_id, data["razorpay_payment_id"])
        self.assert_sales(1, 120)
        confirmation = self.client.get(response.json()["confirmation_url"])
        self.assertContains(confirmation, "Design kit")

    def test_callback_and_json_share_the_same_confirmation(self):
        data = self.payment_details()
        callback = self.client.post(reverse("payment_handler"), data, follow=True)
        self.assertContains(callback, "Design kit")
        self.assertEqual(self.post_verification(data).status_code, 200)
        self.assert_sales(1, 120)

    def test_invalid_signature_leaves_order_unchanged(self):
        invalid = {**self.payment_details(), "razorpay_signature": "invalid"}
        self.assertEqual(self.post_verification(invalid).status_code, 400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "PENDING")
        self.assertFalse(self.order.has_paid)
        self.assert_sales(0, 0)

        self.assertEqual(self.post_verification(self.payment_details()).status_code, 200)
        self.assertEqual(self.post_verification(invalid).status_code, 400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "PAID")
        self.assert_sales(1, 120)

    def test_different_payment_cannot_replace_confirmation(self):
        self.assertEqual(self.post_verification(self.payment_details()).status_code, 200)
        self.assertEqual(self.post_verification(self.payment_details("pay_other")).status_code, 409)
        self.order.refresh_from_db()
        self.assertEqual(self.order.razor_payment_id, "pay_test")
        self.assert_sales(1, 120)

    def test_sales_update_failure_rolls_back_payment(self):
        with patch("myapp.payments.Product.objects.filter") as product_filter:
            product_filter.return_value.update.side_effect = DatabaseError("sales write failed")
            with self.assertLogs("django.request", level="ERROR"), self.assertRaises(DatabaseError):
                self.post_verification(self.payment_details())

        self.order.refresh_from_db()
        self.assertFalse(self.order.has_paid)
        self.assertEqual(self.order.status, "PENDING")
        self.assert_sales(0, 0)
        self.assertEqual(self.post_verification(self.payment_details()).status_code, 200)
        self.assert_sales(1, 120)

    def test_paid_order_requires_signed_confirmation_for_guest(self):
        response = self.post_verification(self.payment_details())
        self.assertEqual(response.status_code, 200)
        for query in ({"order_id": self.order.pk}, {"confirmation": "invalid"}):
            confirmation = self.client.get(reverse("success"), query)
            self.assertRedirects(confirmation, reverse("failed"))

    def test_missing_details_return_bad_request(self):
        self.assertEqual(self.post_verification({}).status_code, 400)
        self.assert_sales(0, 0)

    def test_authorized_payment_remains_pending_until_capture(self):
        data = self.payment_details()
        self.fetch_payment.side_effect = None
        self.fetch_payment.return_value = {**self.captured_payment("pay_test"), "status": "authorized"}
        self.assertEqual(self.post_verification(data).status_code, 202)
        self.assertRedirects(
            self.client.post(reverse("payment_handler"), data), reverse("payment_pending")
        )
        self.assert_sales(0, 0)
        self.fetch_payment.return_value["status"] = "captured"
        self.assertEqual(self.post_verification(data).status_code, 200)
        self.assert_sales(1, 120)

    def test_mismatched_amount_currency_order_or_payment_are_rejected(self):
        self.fetch_payment.side_effect = None
        for field, value in (
            ("amount", 11999), ("currency", "USD"), ("order_id", "order_other"), ("id", "pay_other")
        ):
            with self.subTest(field=field):
                self.fetch_payment.return_value = {**self.captured_payment("pay_test"), field: value}
                self.assertEqual(self.post_verification(self.payment_details()).status_code, 409)
        self.assert_sales(0, 0)

    def test_gateway_timeout_preserves_order(self):
        self.fetch_payment.side_effect = Timeout("test timeout")
        with self.assertLogs("myapp.payments", level="WARNING"):
            response = self.post_verification(self.payment_details())
        self.assertEqual(response.status_code, 503)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "PENDING")
        self.assert_sales(0, 0)

    def test_unknown_order_returns_404(self):
        details = {**self.payment_details(), "razorpay_order_id": "order_missing"}
        self.assertEqual(self.post_verification(details).status_code, 404)
        self.fetch_payment.assert_not_called()

    def test_guest_confirmation_expires(self):
        response = self.post_verification(self.payment_details())
        with patch("django.core.signing.time.time", return_value=2_500_000_000):
            confirmation = self.client.get(response.json()["confirmation_url"])
        self.assertRedirects(confirmation, reverse("failed"))
