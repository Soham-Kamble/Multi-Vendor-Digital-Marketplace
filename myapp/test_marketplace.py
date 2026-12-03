import hashlib
import hmac
import json
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from PIL import Image
from cloudinary import CloudinaryImage
from cloudinary.exceptions import Error as CloudinaryError
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from razorpay.errors import BadRequestError
from requests import Session
from requests.exceptions import Timeout

from .models import OrderDetail, Product


User = get_user_model()


class MarketplaceTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seller = User.objects.create_user("seller", email="seller@example.com")
        cls.buyer = User.objects.create_user("buyer", email="buyer@example.com")
        cls.other = User.objects.create_user("other", email=cls.buyer.email)
        cls.product = Product.objects.create(
            seller=cls.seller, name="Design Kit", description="Assets and templates",
            price=Decimal("99.99"),
        )

    @classmethod
    def make_order(cls, *, buyer=None, product=None, status="PAID", reference="order_test"):
        return OrderDetail.objects.create(
            buyer=buyer,
            customer_email=cls.buyer.email,
            product=product or cls.product,
            product_name_at_checkout=(product or cls.product).name,
            amount=Decimal("99.99"),
            has_paid=status == "PAID",
            status=status,
            razor_order_id=reference,
            razor_payment_id="pay_demo" if status == "PAID" else None,
        )

    def login_api(self, user):
        from rest_framework_simplejwt.tokens import RefreshToken

        return {"Authorization": f"Bearer {RefreshToken.for_user(user).access_token}"}


class StorefrontTests(MarketplaceTestCase):
    def test_public_page_and_product_detail_render_for_guest(self):
        self.assertContains(self.client.get(reverse("index")), self.product.name)
        self.assertContains(self.client.get(reverse("detail", args=[self.product.pk])), "Login to Purchase")
        self.assertEqual(self.client.get(reverse("detail", args=[0])).status_code, 404)

    def test_search_sort_and_next_page_keep_filters(self):
        for index in range(4):
            Product.objects.create(
                name=f"Layout {index}", description="Design resource", seller=self.seller, price=5 + index,
            )
        response = self.client.get(reverse("index"), {"q": "design", "sort": "price_low"})
        self.assertEqual([p.name for p in response.context["page_obj"]], ["Layout 0", "Layout 1", "Layout 2"])
        self.assertContains(response, "q=design&amp;sort=price_low&amp;page=2")
        second = self.client.get(reverse("index"), {"q": "DESIGN", "sort": "price_low", "page": 2})
        self.assertEqual([p.name for p in second.context["page_obj"]], ["Layout 3", "Design Kit"])
        self.assertContains(self.client.get(reverse("index"), {"q": "absent"}), "No products available")

    def test_catalog_api_lists_active_products_and_paginates(self):
        Product.objects.bulk_create([
            Product(name=f"Kit {index}", description="", seller=self.seller, price=index + 1)
            for index in range(21)
        ])
        Product.objects.create(name="Hidden", seller=self.seller, price=1, is_active=False)
        endpoint = reverse("api_products")
        first = self.client.get(endpoint, {"sort": "price_low"})
        second = self.client.get(endpoint, {"sort": "price_low", "page": 2})
        self.assertEqual(first.headers["X-Total-Count"], "22")
        self.assertEqual(first.headers["X-Total-Pages"], "2")
        self.assertEqual(len(first.json()), 20)
        self.assertEqual([product["price"] for product in second.json()], ["21.00", "99.99"])
        filtered = self.client.get(endpoint, {"q": "templates"})
        self.assertEqual([product["name"] for product in filtered.json()], ["Design Kit"])

    def test_archived_product_cannot_be_browsed_or_purchased(self):
        self.product.is_active = False
        self.product.save(update_fields=["is_active"])
        self.client.force_login(self.buyer)
        for route in ("detail", "api_product_detail"):
            self.assertEqual(self.client.get(reverse(route, args=[self.product.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("create_checkout_session", args=[self.product.pk])).status_code, 404)


class AccountTests(MarketplaceTestCase):
    password = "Birch-Lantern-Studio-56"

    def test_browser_signup_errors_render_and_account_can_log_in(self):
        body = {
            "username": "new-buyer", "email": "new@example.com",
            "password1": self.password, "password2": "different",
        }
        invalid = self.client.post(reverse("register"), body)
        self.assertContains(invalid, "password fields didn\u2019t match")
        self.assertFalse(User.objects.filter(username="new-buyer").exists())
        valid = self.client.post(reverse("register"), {**body, "password2": self.password})
        self.assertRedirects(valid, reverse("login"))
        login = self.client.post(reverse("login"), {"username": body["username"], "password": self.password})
        self.assertRedirects(login, reverse("index"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)
        self.assertRedirects(self.client.post(reverse("logout")), reverse("index"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)

    def test_browser_signup_rejects_existing_name_and_invalid_email(self):
        response = self.client.post(reverse("register"), {
            "username": self.buyer.username, "email": "not-an-email",
            "password1": self.password, "password2": self.password,
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("username", response.context["user_form"].errors)
        self.assertIn("email", response.context["user_form"].errors)

    def test_web_protected_pages_redirect_to_the_actual_login_route(self):
        for name in ("dashboard", "purchases", "sales", "createproduct"):
            with self.subTest(name=name):
                path = reverse(name)
                response = self.client.get(path)
                self.assertRedirects(response, f"{reverse('login')}?next={path}")

    def test_api_registration_login_refresh_and_logout(self):
        register = "/api/auth/register/"
        login = "/api/auth/login/"
        refresh = "/api/auth/refresh/"
        logout = "/api/auth/logout/"
        data = {"username": "api-buyer", "email": "api@example.com", "password": self.password}
        weak = self.client.post(register, {**data, "password": "12345"}, content_type="application/json")
        self.assertEqual(weak.status_code, 400)
        self.assertIn("password", weak.json())
        create = self.client.post(register, data, content_type="application/json")
        self.assertEqual(create.status_code, 201)
        self.assertNotIn("password", create.json())
        tokens = self.client.post(login, data, content_type="application/json").json()
        rotation = self.client.post(refresh, {"refresh": tokens["refresh"]}, content_type="application/json")
        self.assertEqual(rotation.status_code, 200)
        rotated = rotation.json()
        old = self.client.post(refresh, {"refresh": tokens["refresh"]}, content_type="application/json")
        self.assertEqual(old.status_code, 401)
        protected = self.client.get(reverse("api_dashboard"), headers={"Authorization": f"Bearer {rotated['access']}"})
        self.assertEqual(protected.status_code, 200)
        logged_out = self.client.post(
            logout, {"refresh": rotated["refresh"]}, content_type="application/json",
            headers={"Authorization": f"Bearer {rotated['access']}"},
        )
        self.assertEqual(logged_out.status_code, 200)
        blocked = self.client.post(refresh, {"refresh": rotated["refresh"]}, content_type="application/json")
        self.assertEqual(blocked.status_code, 401)

    def test_logout_cannot_blacklist_someone_elses_refresh_token(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        buyer_refresh = str(RefreshToken.for_user(self.buyer))
        response = self.client.post(
            "/api/auth/logout/", {"refresh": buyer_refresh}, content_type="application/json",
            headers=self.login_api(self.other),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post(
            "/api/auth/refresh/", {"refresh": buyer_refresh}, content_type="application/json"
        ).status_code, 200)


class ListingTests(MarketplaceTestCase):
    def test_browser_create_and_edit_reject_invalid_prices(self):
        self.client.force_login(self.seller)
        form = {"name": "New listing", "description": "Example", "price": "-1.00"}
        response = self.client.post(reverse("createproduct"), form)
        self.assertIn("price", response.context["product_form"].errors)
        self.assertFalse(Product.objects.filter(name=form["name"]).exists())
        self.assertRedirects(self.client.post(
            reverse("createproduct"), {**form, "price": "12.45"}
        ), reverse("dashboard"))
        item = Product.objects.get(name=form["name"])
        self.assertEqual(item.price, Decimal("12.45"))
        self.assertRedirects(self.client.post(
            reverse("editproduct", args=[item.pk]), {**form, "price": "12.46"}
        ), reverse("dashboard"))
        item.refresh_from_db()
        self.assertEqual(item.price, Decimal("12.46"))

    def test_browser_edit_missing_or_other_sellers_listing_is_404(self):
        self.client.force_login(self.other)
        for name in ("editproduct", "delete"):
            self.assertEqual(self.client.get(reverse(name, args=[self.product.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("editproduct", args=[0])).status_code, 404)

    def test_archive_and_restore_keep_paid_purchase(self):
        self.make_order(buyer=self.buyer)
        self.client.force_login(self.seller)
        archive = reverse("delete", args=[self.product.pk])
        self.assertContains(self.client.get(archive), "Archive listing")
        self.assertRedirects(self.client.post(archive), reverse("dashboard"))
        self.assertContains(self.client.get(reverse("dashboard")), "Archived")
        self.assertEqual(self.client.get(reverse("detail", args=[self.product.pk])).status_code, 404)
        with self.assertRaises(ProtectedError):
            self.product.delete()
        restore = reverse("product_restore", args=[self.product.pk])
        self.assertEqual(self.client.get(restore).status_code, 405)
        self.assertRedirects(self.client.post(restore), reverse("dashboard"))
        self.assertEqual(self.client.get(reverse("detail", args=[self.product.pk])).status_code, 200)
        self.assertEqual(OrderDetail.objects.filter(product=self.product, has_paid=True).count(), 1)

    def test_archived_product_can_be_edited_before_restore(self):
        self.product.is_active = False
        self.product.price = Decimal("0.00")
        self.product.save(update_fields=["is_active", "price"])
        self.client.force_login(self.seller)
        restore = reverse("product_restore", args=[self.product.pk])
        response = self.client.post(restore, follow=True)
        self.assertContains(response, "Update the listing price")
        self.assertFalse(Product.objects.get(pk=self.product.pk).is_active)

    def test_api_listing_write_scopes_and_price_validation(self):
        create = reverse("api_product_create")
        edit = reverse("api_product_edit", args=[self.product.pk])
        archive = reverse("api_product_delete", args=[self.product.pk])
        listing = {"name": "API item", "description": "Example", "price": "11.11", "seller": self.seller.pk}
        unauthenticated = self.client.post(create, listing, content_type="application/json")
        self.assertEqual(unauthenticated.status_code, 401)
        buyer_token = self.login_api(self.buyer)
        seller_token = self.login_api(self.seller)
        self.assertEqual(self.client.put(edit, {"price": "11.11"}, content_type="application/json", headers=buyer_token).status_code, 403)
        self.assertEqual(self.client.delete(archive, headers=buyer_token).status_code, 403)
        invalid = self.client.post(create, {**listing, "price": "12.345"}, content_type="application/json", headers=buyer_token)
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.post(create, listing, content_type="application/json", headers=buyer_token).status_code, 201)
        self.assertEqual(Product.objects.get(name="API item").seller_id, self.buyer.pk)
        self.assertEqual(self.client.put(edit, {"price": "11.11"}, content_type="application/json", headers=seller_token).status_code, 200)
        self.make_order(buyer=self.buyer)
        self.assertEqual(self.client.delete(archive, headers=seller_token).status_code, 200)
        self.assertTrue(OrderDetail.objects.filter(product=self.product).exists())

    def test_valid_image_reaches_storage_and_non_image_is_rejected(self):
        self.client.force_login(self.seller)
        url = reverse("createproduct")
        data = {"name": "With image", "description": "Example", "price": "3.45"}
        invalid = SimpleUploadedFile("fake.png", b"not an image", "image/png")
        response = self.client.post(url, {**data, "image": invalid})
        self.assertIn("image", response.context["product_form"].errors)
        image = BytesIO()
        Image.new("RGB", (4, 4)).save(image, format="PNG")
        valid = SimpleUploadedFile("valid.png", image.getvalue(), "image/png")
        with patch("cloudinary.uploader.upload_resource", return_value=CloudinaryImage("marketplace/demo", format="png")) as upload:
            create = self.client.post(url, {**data, "image": valid})
            self.assertRedirects(create, reverse("dashboard"), fetch_redirect_response=False)
        upload.assert_called_once()
        item = Product.objects.get(name=data["name"])
        self.assertEqual(item.image.public_id, "marketplace/demo")
        self.assertRedirects(self.client.post(reverse("editproduct", args=[item.pk]), data), reverse("dashboard"), fetch_redirect_response=False)
        item.refresh_from_db()
        self.assertEqual(item.image.public_id, "marketplace/demo")


    def test_image_provider_failure_keeps_listing_out_of_catalog(self):
        self.client.force_login(self.seller)
        image = BytesIO()
        Image.new("RGB", (4, 4)).save(image, format="PNG")
        data = {"name": "Upload failure", "description": "Example", "price": "3.45"}

        def upload():
            return SimpleUploadedFile("valid.png", image.getvalue(), "image/png")

        with patch("cloudinary.uploader.upload_resource", side_effect=CloudinaryError("provider detail")):
            web = self.client.post(reverse("createproduct"), {**data, "image": upload()})
            api = self.client.post(
                reverse("api_product_create"), {**data, "image": upload()}, headers=self.login_api(self.seller)
            )
        self.assertContains(web, "Image upload is temporarily unavailable.")
        self.assertEqual(api.status_code, 503)
        self.assertEqual(api.json()["detail"], "Image upload is temporarily unavailable.")
        self.assertFalse(Product.objects.filter(name=data["name"]).exists())


@override_settings(RAZOR_KEY_ID="test-key", RAZOR_SECRET_KEY="test-secret")
class CheckoutStartTests(MarketplaceTestCase):
    def setUp(self):
        self.url = reverse("create_checkout_session", args=[self.product.pk])

    @override_settings(RAZOR_KEY_ID="rzp_test_example")
    def test_sandbox_checkout_is_visible_and_labeled_when_both_keys_are_set(self):
        self.client.force_login(self.buyer)
        url = reverse("detail", args=[self.product.pk])
        response = self.client.get(url)
        self.assertContains(response, "Buy Now")
        self.assertContains(response, "Razorpay test mode")
        self.assertContains(response, "On desktop, choose Card or Netbanking")
        self.assertContains(response, "success@razorpay")
        self.assertNotContains(response, "test-secret")
        with self.settings(RAZOR_SECRET_KEY=None):
            response = self.client.get(url)
            self.assertContains(response, "Checkout is temporarily unavailable.")
            self.assertNotContains(response, "Buy Now")

    def test_post_requires_login_and_browser_csrf(self):
        self.assertEqual(self.client.post(self.url).status_code, 401)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.buyer)
        self.assertEqual(browser.post(self.url).status_code, 403)
        detail = browser.get(reverse("detail", args=[self.product.pk]))
        self.assertContains(detail, "csrfmiddlewaretoken")
        self.assertNotContains(detail, "flows:")
        with patch("razorpay.resources.order.Order.create", return_value={"id": "order_new", "amount": 9999, "currency": "INR"}):
            response = browser.post(self.url, headers={"X-CSRFToken": browser.cookies["csrftoken"].value})
        self.assertEqual(response.status_code, 200)

    def test_checkout_uses_exact_paise_and_ignores_user_supplied_price_and_email(self):
        self.client.force_login(self.buyer)
        remote = {"id": "order_new", "amount": 9999, "currency": "INR"}
        with patch("razorpay.resources.order.Order.create", return_value=remote) as create:
            response = self.client.post(
                self.url, {"amount": 1, "email": self.seller.email}, content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)
        create.assert_called_once_with({"amount": 9999, "currency": "INR"}, timeout=8)
        self.assertEqual(response.json()["amount"], 9999)
        order = OrderDetail.objects.get(razor_order_id=remote["id"])
        self.assertEqual(order.buyer_id, self.buyer.pk)
        self.assertEqual(order.customer_email, self.buyer.email)
        self.assertEqual(order.amount, Decimal("99.99"))
        self.assertEqual(order.status, "PENDING")
        self.assertEqual(response.json()["close_checkout_url"], reverse("close_checkout", args=[order.pk]))

    def test_high_value_checkout_preserves_the_full_amount(self):
        Product.objects.filter(pk=self.product.pk).update(price=Decimal("80000.00"))
        self.client.force_login(self.buyer)
        remote = {"id": "order_high_value", "amount": 8_000_000, "currency": "INR"}
        with patch("razorpay.resources.order.Order.create", return_value=remote) as create:
            response = self.client.post(self.url)
        create.assert_called_once_with({"amount": 8_000_000, "currency": "INR"}, timeout=8)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(OrderDetail.objects.get().amount, Decimal("80000.00"))

    def test_gateway_order_limit_has_a_distinct_error(self):
        self.client.force_login(self.buyer)
        rejection = BadRequestError("Amount exceeds maximum amount allowed.")
        with patch("razorpay.resources.order.Order.create", side_effect=rejection):
            with self.assertLogs("myapp.payments", level="WARNING"):
                response = self.client.post(self.url)
        self.assertEqual(response.status_code, 422)
        self.assertIn("order limit", response.json()["error"])
        self.assertFalse(OrderDetail.objects.exists())

    def test_own_listing_and_missing_account_email_do_not_create_an_order(self):
        self.client.force_login(self.seller)
        user = User.objects.create_user("no-email")
        with patch("razorpay.resources.order.Order.create") as create:
            self.assertEqual(self.client.post(self.url).status_code, 400)
            self.client.force_login(user)
            self.assertEqual(self.client.post(self.url).status_code, 400)
        create.assert_not_called()

    def test_gateway_errors_do_not_create_local_orders(self):
        self.client.force_login(self.buyer)
        with patch("razorpay.resources.order.Order.create", side_effect=Timeout), self.assertLogs("myapp.payments", level="WARNING"):
            self.assertEqual(self.client.post(self.url).status_code, 503)
        with patch("razorpay.resources.order.Order.create", return_value={"id": "order_invalid", "amount": 1, "currency": "INR"}):
            self.assertEqual(self.client.post(self.url).status_code, 503)
        self.assertFalse(OrderDetail.objects.exists())


@override_settings(RAZOR_WEBHOOK_SECRET="test-webhook-secret")
class WebhookTests(MarketplaceTestCase):
    def setUp(self):
        self.order = self.make_order(buyer=self.buyer, status="PENDING")
        self.url = reverse("razorpay_webhook")
        self.payment = {
            "id": "pay_test", "order_id": self.order.razor_order_id, "status": "captured",
            "currency": "INR", "amount": 9999,
        }

    def post_event(self, *, event="payment.captured", signature=None, payment=None):
        data = {"event": event, "payload": {"payment": {"entity": payment or self.payment}}}
        body = json.dumps(data, indent=2).encode()
        return self.post_raw(body, signature)

    def post_raw(self, body, signature=None):
        signature = signature or hmac.new(b"test-webhook-secret", body, hashlib.sha256).hexdigest()
        return self.client.post(
            self.url, body, content_type="application/json", headers={"X-Razorpay-Signature": signature},
        )

    def test_captured_webhook_recovers_checkout_without_browser_and_is_replay_safe(self):
        self.assertEqual(self.post_event().status_code, 204)
        self.assertEqual(self.post_event().status_code, 204)
        self.assertEqual(self.post_event(event="payment.authorized").status_code, 204)
        self.order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.order.status, "PAID")
        self.assertIsNotNone(self.order.paid_at)
        self.assertEqual(self.product.total_sales, 1)
        self.assertEqual(self.product.total_sales_amount, Decimal("99.99"))
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get(reverse("purchases")), "View order")
        self.assertContains(self.client.get(reverse("order_detail", args=[self.order.pk])), "Download receipt")

    def test_closed_checkout_is_neutral_and_late_capture_still_marks_it_paid(self):
        close_url = reverse("close_checkout", args=[self.order.pk])
        detail_url = reverse("order_detail", args=[self.order.pk])
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get(reverse("purchases")), "Pending")

        self.assertEqual(self.client.post(close_url).status_code, 204)
        self.order.refresh_from_db()
        closed_at = self.order.checkout_closed_at
        self.assertIsNotNone(closed_at)
        self.assertEqual(self.order.status, OrderDetail.Status.PENDING)

        self.assertEqual(self.client.post(close_url).status_code, 204)
        self.order.refresh_from_db()
        self.assertEqual(self.order.checkout_closed_at, closed_at)
        purchases = self.client.get(reverse("purchases"))
        self.assertContains(purchases, "Checkout closed")
        self.assertNotContains(purchases, "Review payment")
        self.assertContains(self.client.get(detail_url), "Check payment status")

        self.assertEqual(self.post_event().status_code, 204)
        self.assertEqual(self.client.post(close_url).status_code, 204)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderDetail.Status.PAID)
        self.assertContains(self.client.get(detail_url), "Download receipt")
        self.assertNotContains(self.client.get(reverse("purchases")), "Checkout closed")

    def test_only_the_buyer_can_close_checkout_with_a_csrf_protected_post(self):
        close_url = reverse("close_checkout", args=[self.order.pk])
        browser = Client(enforce_csrf_checks=True)
        self.assertEqual(browser.post(close_url).status_code, 403)
        browser.force_login(self.seller)
        browser.get(reverse("purchases"))
        token = browser.cookies["csrftoken"].value
        self.assertEqual(browser.post(close_url, headers={"X-CSRFToken": token}).status_code, 404)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.checkout_closed_at)

        browser.force_login(self.buyer)
        self.assertEqual(browser.get(close_url).status_code, 405)
        self.assertEqual(browser.post(close_url).status_code, 403)
        detail_url = reverse("order_detail", args=[self.order.pk])
        self.assertContains(browser.get(detail_url), "Mark checkout closed")
        token = browser.cookies["csrftoken"].value
        response = browser.post(close_url, {"return_to_order": "1", "csrfmiddlewaretoken": token})
        self.assertRedirects(response, detail_url)
        self.assertContains(browser.get(detail_url), "Checkout closed")
        self.assertNotContains(browser.get(detail_url), "Mark checkout closed")

    def test_invalid_signature_and_malformed_payload_do_not_change_order(self):
        self.assertEqual(self.post_event(signature="invalid").status_code, 400)
        for payload in (b'{', b'null', b'{"event":"payment.captured","payload":{}}'):
            with self.subTest(payload=payload):
                self.assertEqual(self.post_raw(payload).status_code, 400)
        self.order.refresh_from_db()
        self.assertFalse(self.order.has_paid)

    def test_webhook_ignores_unknown_orders_and_rejects_amount_or_payment_conflict(self):
        self.assertEqual(self.post_event(payment={**self.payment, "order_id": "order_unknown"}).status_code, 204)
        self.assertEqual(self.post_event(payment={**self.payment, "amount": 200}).status_code, 409)
        self.order.refresh_from_db()
        self.assertFalse(self.order.has_paid)
        self.assertEqual(self.post_event().status_code, 204)
        self.assertEqual(self.post_event(payment={**self.payment, "id": "pay_different"}).status_code, 409)
        self.order.refresh_from_db()
        self.assertEqual(self.order.razor_payment_id, "pay_test")

    @override_settings(RAZOR_WEBHOOK_SECRET="")
    def test_disabled_webhook_reports_unavailable(self):
        self.assertEqual(self.post_event().status_code, 503)


class PurchaseAndReportingTests(MarketplaceTestCase):
    def test_orders_stay_with_buyer_even_when_email_changes_or_is_shared(self):
        paid = self.make_order(buyer=self.buyer)
        pending = self.make_order(buyer=self.buyer, status="PENDING", reference="order_pending")
        self.make_order(reference="order_legacy")
        self.buyer.email = "updated@example.com"
        self.buyer.save(update_fields=["email"])
        self.client.force_login(self.buyer)
        response = self.client.get(reverse("purchases"))
        self.assertEqual([order.pk for order in response.context["page_obj"]], [pending.pk, paid.pk])
        api = reverse("api_purchases")
        self.assertEqual([order["id"] for order in self.client.get(api, headers=self.login_api(self.buyer)).json()], [paid.pk])
        self.assertEqual(self.client.get(api, headers=self.login_api(self.other)).json(), [])

    def test_receipt_download_is_restricted_to_paid_order_owner(self):
        paid = self.make_order(buyer=self.buyer)
        pending = self.make_order(buyer=self.buyer, status="PENDING", reference="order_pending")
        receipt = reverse("download_receipt", args=[paid.pk])
        self.assertEqual(self.client.get(receipt).status_code, 302)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(receipt).status_code, 404)
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse("download_receipt", args=[pending.pk])).status_code, 404)
        response = self.client.get(receipt)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "application/pdf")
        self.assertIn(f"receipt-{paid.pk}.pdf", response.headers["Content-Disposition"])
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertTrue(b"".join(response.streaming_content).startswith(b"%PDF-"))

    def test_receipt_and_history_keep_the_checkout_listing_name(self):
        self.make_order(buyer=self.buyer)
        self.product.name = "Renamed"
        self.product.save(update_fields=["name"])
        self.client.force_login(self.buyer)
        response = self.client.get(reverse("purchases"))
        self.assertContains(response, "Design Kit")
        self.assertNotContains(response, "Renamed")

    def test_reporting_totals_include_only_the_sellers_paid_orders_and_window_daily_chart(self):
        self.make_order(buyer=self.buyer)
        old = self.make_order(buyer=self.buyer, reference="order_older")
        OrderDetail.objects.filter(pk=old.pk).update(created_on=timezone.now() - timedelta(days=40))
        self.make_order(buyer=self.buyer, status="PENDING", reference="order_pending")
        other_product = Product.objects.create(name="Other", seller=self.other, price=10)
        self.make_order(buyer=self.buyer, product=other_product, reference="order_other")
        duplicate_name = Product.objects.create(name=self.product.name, seller=self.seller, price=10)
        self.make_order(buyer=self.buyer, product=duplicate_name, reference="order_duplicate_name")
        self.client.force_login(self.seller)
        html = self.client.get(reverse("sales"))
        self.assertContains(html, "30-Day Sales")
        self.assertEqual(html.context["total_sales"], Decimal("299.97"))
        self.assertEqual(html.context["monthly_sales"], Decimal("199.98"))
        self.assertEqual(html.context["weekly_sales"], Decimal("199.98"))
        api = self.client.get(reverse("api_sales"), headers=self.login_api(self.seller)).json()
        self.assertEqual(api["total_sales"], 299.97)
        self.assertEqual(len(api["daily_sales_sums"]), 1)
        self.assertEqual(api["daily_sales_sums"][0]["sum"], 199.98)
        self.assertEqual(len(api["product_sales_sums"]), 2)

    def test_empty_report_returns_zeroes(self):
        response = self.client.get(reverse("api_sales"), headers=self.login_api(self.seller))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total_sales"], 0)
        self.assertEqual(response.json()["daily_sales_sums"], [])


class LiveStorefrontTests(StaticLiveServerTestCase):
    def test_session_and_csrf_flow_over_http(self):
        password = "Birch-Lantern-Studio-56"
        user = User.objects.create_user("http-buyer", email="http@example.com", password=password)
        product = Product.objects.create(name="HTTP Design Kit", seller=user, price=10)
        with Session() as browser:
            catalog = browser.get(self.live_server_url, params={"q": "HTTP Design"}, timeout=5)
            self.assertEqual(catalog.status_code, 200)
            self.assertIn("HTTP Design Kit", catalog.text)
            self.assertIn('/static/myapp/marketplace.js', catalog.text)
            self.assertNotIn('checkout.js', catalog.text)
            self.assertNotIn('chart.umd', catalog.text)
            self.assertIn('form="catalog-search"', catalog.text)
            self.assertIn('aria-label="Remove search filter"', catalog.text)
            stylesheet = browser.get(self.live_server_url + "/static/myapp/marketplace.css", timeout=5)
            self.assertEqual(stylesheet.status_code, 200)
            self.assertIn("prefers-reduced-motion", stylesheet.text)
            self.assertIn(".bg-accent-soft", stylesheet.text)
            interactions = browser.get(self.live_server_url + "/static/myapp/marketplace.js", timeout=5)
            self.assertEqual(interactions.status_code, 200)
            login_url = self.live_server_url + reverse("login")
            dashboard_path = reverse("dashboard")
            sign_in = browser.get(login_url, params={"next": dashboard_path}, timeout=5)
            self.assertEqual(sign_in.status_code, 200)
            self.assertIn(f'name="next" value="{dashboard_path}"', sign_in.text)
            credentials = {"username": user.username, "password": password, "next": dashboard_path}
            denied = browser.post(login_url, credentials, timeout=5)
            self.assertEqual(denied.status_code, 403)
            credentials["csrfmiddlewaretoken"] = browser.cookies["csrftoken"]
            signed_in = browser.post(login_url, credentials, timeout=5)
            self.assertEqual(signed_in.url, self.live_server_url + dashboard_path)
            self.assertIn("HTTP Design Kit", signed_in.text)
            self.assertIn("Signed in as", signed_in.text)
            self.assertIn(">http-buyer</p>", signed_in.text)
            for route, args in (("createproduct", []), ("editproduct", [product.pk])):
                with self.subTest(route=route):
                    listing_form = browser.get(self.live_server_url + reverse(route, args=args), timeout=5)
                    self.assertEqual(listing_form.status_code, 200)
                    self.assertIn('name="image"', listing_form.text)
                    self.assertNotIn('name="download"', listing_form.text)
