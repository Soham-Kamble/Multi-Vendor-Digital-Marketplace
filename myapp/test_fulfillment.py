import hashlib
import hmac
import json
from io import BytesIO
from tempfile import TemporaryDirectory
from time import time
from unittest.mock import patch
from zipfile import ZipFile

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from requests.exceptions import Timeout

from .models import OrderDetail, ProductDownload
from .private_files import PrivateFileStorage
from .test_marketplace import MarketplaceTestCase


@override_settings(RAZOR_KEY_ID="test-key", RAZOR_SECRET_KEY="test-secret", RAZOR_WEBHOOK_SECRET="test-webhook")
class FulfillmentTests(MarketplaceTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.storage = PrivateFileStorage(location=directory)
        self.enterContext(patch.object(ProductDownload._meta.get_field("file"), "storage", self.storage))
        cache.clear()
        self.edit_url = reverse("editproduct", args=[self.product.pk])

    def upload(self, name="studio.zip", contents="version one"):
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("readme.txt", contents)
        payload = buffer.getvalue()
        self.client.force_login(self.seller)
        response = self.client.post(self.edit_url, {
            "name": self.product.name, "description": self.product.description,
            "price": self.product.price, "download": SimpleUploadedFile(name, payload),
        })
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)
        return self.product.download_versions.latest("pk"), payload

    def checkout(self):
        self.client.force_login(self.buyer)
        with patch("razorpay.resources.order.Order.create", return_value={
            "id": "order_fulfillment", "amount": 9999, "currency": "INR",
        }):
            response = self.client.post(reverse("create_checkout_session", args=[self.product.pk]))
        self.assertEqual(response.status_code, 200)
        return OrderDetail.objects.get(razor_order_id="order_fulfillment")

    def capture(self, order):
        return {"id": "pay_fulfillment", "order_id": order.razor_order_id,
                "amount": 9999, "currency": "INR", "status": "captured"}

    def order_url(self, order):
        return reverse("order_detail", args=[order.pk])

    def download_link(self, order):
        return self.client.get(self.order_url(order)).context["download_url"]

    def deliver_event(self, payment):
        body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": payment}}}).encode()
        token = hmac.new(b"test-webhook", body, hashlib.sha256).hexdigest()
        return self.client.post(reverse("razorpay_webhook"), body, content_type="application/json",
                                headers={"X-Razorpay-Signature": token})

    def test_sandbox_journey_and_duplicate_capture_deliver_only_original_file(self):
        original, contents = self.upload()
        order = self.checkout()
        self.assertEqual(order.download_asset_id, original.pk)
        self.assertIsNone(self.download_link(order))
        self.assertContains(self.client.get(self.order_url(order)), "Check payment status")

        replacement, _ = self.upload("studio-v2.zip", "version two")
        self.assertNotEqual(replacement.pk, original.pk)
        self.assertEqual(self.deliver_event(self.capture(order)).status_code, 204)
        self.assertEqual(self.deliver_event(self.capture(order)).status_code, 204)
        self.product.refresh_from_db()
        self.assertEqual(self.product.total_sales, 1)
        self.assertEqual(self.product.total_sales_amount, order.amount)

        self.client.force_login(self.buyer)
        url = self.download_link(order)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), contents)
        self.assertIn("studio.zip", response["Content-Disposition"])
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertContains(self.client.get(self.order_url(order)), "Download receipt")
        with self.assertRaises(ValueError):
            _ = original.file.url
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(self.order_url(order)).status_code, 404)

    def test_missing_tampered_expired_and_cross_order_links(self):
        asset, _ = self.upload()
        order = self.checkout()
        self.assertEqual(self.deliver_event(self.capture(order)).status_code, 204)
        url = self.download_link(order)
        path, query = url.split("?", 1)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(url + "x").status_code, 404)

        another = self.make_order(buyer=self.buyer, reference="order_second")
        OrderDetail.objects.filter(pk=another.pk).update(download_asset=asset)
        wrong_order = reverse("download_product", args=[another.pk])
        self.assertEqual(self.client.get(wrong_order + "?" + query).status_code, 404)
        with patch("django.core.signing.time.time", return_value=time() + 301):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.head(self.download_link(order)).status_code, 200)
        asset.file.delete(save=False)
        self.assertEqual(self.client.get(self.download_link(order)).status_code, 404)

    def test_upload_rejects_invalid_content_oversize_and_non_owner(self):
        form = {"name": self.product.name, "description": self.product.description, "price": self.product.price}
        self.client.force_login(self.other)
        denied = self.client.post(self.edit_url, {**form, "download": SimpleUploadedFile("file.pdf", b"%PDF-")})
        self.assertEqual(denied.status_code, 404)
        self.client.force_login(self.seller)
        for name, data in (
            ("file.pdf", b"not a document"), ("file.zip", b"PK\x03\x04invalid"),
            ("file.exe", b"%PDF-"), ("huge.pdf", b"%PDF-" + b"0" * (25 * 1024 * 1024)),
        ):
            with self.subTest(name=name):
                response = self.client.post(self.edit_url, {**form, "download": SimpleUploadedFile(name, data)})
                self.assertIn("download", response.context["product_form"].errors)
        self.assertEqual(ProductDownload.objects.count(), 0)

    def test_unsaved_asset_is_removed_if_database_insert_fails(self):
        with patch.object(ProductDownload, "save", side_effect=OSError("simulated save failure")):
            self.client.force_login(self.seller)
            response = self.client.post(self.edit_url, {
                "name": "Updated", "description": self.product.description, "price": self.product.price,
                "download": SimpleUploadedFile("kit.pdf", b"%PDF-1.4\n"),
            })
        self.assertContains(response, "Product file storage is temporarily unavailable.")
        self.product.refresh_from_db()
        self.assertNotEqual(self.product.name, "Updated")
        self.assertFalse(ProductDownload.objects.exists())
        self.assertEqual(self.storage.listdir("assets")[1], [])

    def test_manual_recovery_checks_owner_csrf_and_is_idempotent(self):
        order = self.checkout()
        endpoint = reverse("check_order_payment", args=[order.pk])
        self.assertEqual(self.client.get(endpoint).status_code, 405)
        signed_in = Client(enforce_csrf_checks=True)
        signed_in.force_login(self.buyer)
        with patch("razorpay.resources.order.Order.payments", return_value={"items": [self.capture(order)]}) as lookup:
            rejected = signed_in.post(endpoint)
            self.assertContains(rejected, "Back to your order", status_code=403)
            self.assertContains(rejected, self.order_url(order), status_code=403)
            self.assertNotContains(rejected, "CSRF", status_code=403)
            self.client.force_login(self.other)
            self.assertEqual(self.client.post(endpoint).status_code, 404)
            lookup.assert_not_called()
            order_url = self.order_url(order)
            fresh_page = signed_in.get(order_url, secure=True)
            self.assertEqual(fresh_page["Referrer-Policy"], "same-origin")
            token = {"csrfmiddlewaretoken": str(fresh_page.context["csrf_token"])}
            blocked = signed_in.post(endpoint, token, secure=True, headers={"Origin": "null"})
            self.assertEqual(blocked.status_code, 403)
            lookup.assert_not_called()
            self.assertRedirects(
                signed_in.post(endpoint, token, secure=True, headers={"Referer": f"https://testserver{order_url}"}),
                order_url, fetch_redirect_response=False,
            )
            self.client.force_login(self.buyer)
            self.assertRedirects(self.client.post(endpoint), order_url)
            lookup.assert_called_once_with(order.razor_order_id, timeout=8)
        order.refresh_from_db()
        self.assertTrue(order.has_paid)
        self.product.refresh_from_db()
        self.assertEqual(self.product.total_sales, 1)

    def test_manual_recovery_rejects_uncertain_or_conflicting_gateway_results(self):
        order = self.checkout()
        endpoint = reverse("check_order_payment", args=[order.pk])
        captured = self.capture(order)
        for result, message in (
            ({"items": [{**captured, "status": "authorized"}]}, "has not confirmed"),
            ({"items": [None]}, "temporarily unavailable"),
            ({"items": [{**captured, "amount": 1}]}, "could not be matched"),
            ({"items": [captured, {**captured, "id": "pay_conflict"}]}, "could not be matched"),
        ):
            with self.subTest(result=result), patch("razorpay.resources.order.Order.payments", return_value=result):
                cache.clear()
                self.assertContains(self.client.post(endpoint, follow=True), message)
        cache.clear()
        with patch("razorpay.resources.order.Order.payments", side_effect=Timeout), self.assertLogs("myapp.payments"):
            self.assertContains(self.client.post(endpoint, follow=True), "temporarily unavailable")
        self.assertFalse(OrderDetail.objects.get(pk=order.pk).has_paid)

    def test_purchase_history_is_paginated_without_other_accounts(self):
        for index in range(13):
            self.make_order(buyer=self.buyer, status="PENDING", reference=f"order_buyer_{index}")
        self.make_order(buyer=self.other, reference="order_other")
        self.client.force_login(self.buyer)
        first = self.client.get(reverse("purchases")).context["page_obj"]
        second = self.client.get(reverse("purchases"), {"page": 2}).context["page_obj"]
        self.assertEqual(len(first), 12)
        self.assertEqual(len(second), 1)
        self.assertTrue(all(order.buyer_id == self.buyer.pk for order in [*first, *second]))

    def test_paid_order_without_file_offers_receipt_without_warning(self):
        order = self.make_order(buyer=self.buyer)
        self.client.force_login(self.buyer)
        response = self.client.get(self.order_url(order))
        self.assertContains(response, "Download receipt")
        self.assertNotContains(response, "does not include a downloadable file")
        self.assertNotContains(response, "Download product")
