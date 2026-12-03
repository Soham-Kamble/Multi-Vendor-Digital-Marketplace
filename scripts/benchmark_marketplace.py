"""Run an isolated, synthetic benchmark for catalog and purchase-history rendering."""

import math
import os
import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["RENDER"] = "1"
os.environ["DJANGO_SETTINGS_MODULE"] = "mysite.test_settings"

import django

django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db import connection
from django.test import Client
from django.test.utils import get_runner

from myapp.models import OrderDetail, Product
from myapp.reporting import buyer_orders


def measure(label, request, count=40):
    samples = []
    for index in range(count + 4):
        start = perf_counter()
        response = request()
        elapsed = (perf_counter() - start) * 1000
        if response.status_code != 200:
            raise RuntimeError(f"{label} failed with HTTP {response.status_code}.")
        if index >= 4:
            samples.append(elapsed)
    p95 = sorted(samples)[math.ceil(count * 0.95) - 1]
    print(f"{label}: p95 {p95:.2f} ms; {len(response.content):,} HTML bytes")


def benchmark():
    user = get_user_model()
    seller = user.objects.create_user("benchmark-seller")
    buyer = user.objects.create_user("benchmark-buyer")
    others = user.objects.bulk_create([user(username=f"benchmark-user-{index}") for index in range(80)])
    listings = Product.objects.bulk_create([
        Product(seller=seller, name=f"Design resource {index}", description="Editable design assets", price=29)
        for index in range(6000)
    ])
    OrderDetail.objects.bulk_create([
        OrderDetail(
            buyer=buyer if index % 20 == 0 else others[index % len(others)],
            product=listings[index % len(listings)], customer_email="buyer@example.invalid",
            amount=29, has_paid=True, status="PAID", razor_order_id=f"order_bench_{index}",
        )
        for index in range(24000)
    ], batch_size=500)
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE myapp_orderdetail")

    browser = Client()
    browser.force_login(buyer)
    print(f"{connection.vendor}: 6,000 listings, 24,000 orders, 1,200 for the benchmark buyer")
    measure("Catalog search", lambda: browser.get("/", {"q": "design", "sort": "price_low"}))
    measure("Purchase history (12 orders)", lambda: browser.get("/purchases/"))
    with patch("myapp.views.Paginator", side_effect=lambda orders, _: Paginator(orders, 5000)):
        measure("Unbounded purchase history (same endpoint)", lambda: browser.get("/purchases/"))
    print("Purchase query plan for the first 12 orders")
    print(buyer_orders(buyer, paid_only=False)[:12].explain())


if __name__ == "__main__":
    runner = get_runner(settings)(verbosity=0)
    configuration = runner.setup_databases()
    try:
        benchmark()
    finally:
        runner.teardown_databases(configuration)
