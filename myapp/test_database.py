from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from .models import OrderDetail, Product
from .payments import finalize_captured_payment


class DatabaseConcurrencyTests(TransactionTestCase):
    def test_concurrent_callbacks_record_each_order_once(self):
        if connection.vendor != "postgresql":
            self.skipTest("Concurrent payment writes are tested on PostgreSQL")
        user = get_user_model()
        seller = user.objects.create_user("seller")
        buyer = user.objects.create_user("buyer")
        product = Product.objects.create(seller=seller, name="Kit", price=Decimal("30.15"))
        first, second = [
            OrderDetail.objects.create(
                buyer=buyer, customer_email="buyer@example.com", product=product,
                amount=product.price, razor_order_id=f"order_{suffix}",
            )
            for suffix in ("first", "second")
        ]
        barrier = Barrier(3, timeout=15)

        def confirm(order_pk, payment_id):
            try:
                order = OrderDetail.objects.get(pk=order_pk)
                barrier.wait()
                finalize_captured_payment(order, {
                    "id": payment_id, "order_id": order.razor_order_id,
                    "status": "captured", "currency": "INR", "amount": 3015,
                })
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=3) as pool:
            callbacks = [
                pool.submit(confirm, first.pk, "pay_first"),
                pool.submit(confirm, first.pk, "pay_first"),
                pool.submit(confirm, second.pk, "pay_second"),
            ]
            for callback in callbacks:
                callback.result(timeout=20)

        product.refresh_from_db()
        self.assertEqual(product.total_sales, 2)
        self.assertEqual(product.total_sales_amount, Decimal("60.30"))
        self.assertEqual(OrderDetail.objects.filter(product=product, has_paid=True).count(), 2)


class ExistingOrderMigrationTests(TransactionTestCase):
    def test_existing_purchases_are_preserved_without_assigning_by_email(self):
        previous = ("myapp", "0017_remove_orderdetail_receipt")
        current = MigrationExecutor(connection).loader.graph.leaf_nodes("myapp")
        MigrationExecutor(connection).migrate([previous])
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(current))

        historical = MigrationExecutor(connection).loader.project_state([previous]).apps
        seller = historical.get_model("auth", "User").objects.create(username="seller")
        historical.get_model("auth", "User").objects.create(username="buyer", email="buyer@example.com")
        product = historical.get_model("myapp", "Product").objects.create(
            seller=seller, name="Existing listing", price=49.95, total_sales=9, total_sales_amount=441,
        )
        historical_order = historical.get_model("myapp", "OrderDetail")
        historical_order.objects.create(customer_email="buyer@example.com", product=product, amount=10, razor_order_id="TEMP")
        historical_order.objects.create(customer_email="buyer@example.com", product=product, amount=20, razor_order_id="TEMP")
        old = historical_order.objects.create(
            customer_email="buyer@example.com", product=product, amount=49,
            razor_order_id="order_legacy", razor_payment_id="pay_legacy", status="FAILED", has_paid=True,
        )
        MigrationExecutor(connection).migrate(current)

        migrated = OrderDetail.objects.get(pk=old.pk)
        self.assertIsNone(migrated.buyer_id)
        self.assertIsNone(migrated.download_asset_id)
        self.assertIsNone(migrated.checkout_closed_at)
        self.assertEqual(migrated.amount, Decimal("49.00"))
        self.assertEqual(migrated.status, "PAID")
        self.assertEqual(migrated.product_name_at_checkout, "Existing listing")
        self.assertEqual(migrated.product.price, Decimal("49.95"))
        self.assertEqual(migrated.product.total_sales, 1)
        self.assertEqual(migrated.product.total_sales_amount, Decimal("49.00"))
        self.assertEqual(OrderDetail.objects.filter(razor_order_id="TEMP").count(), 2)
