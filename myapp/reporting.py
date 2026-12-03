from datetime import timedelta

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from .models import OrderDetail


def buyer_orders(buyer, *, paid_only=True):
    orders = OrderDetail.objects.filter(buyer=buyer)
    if paid_only:
        orders = orders.filter(status=OrderDetail.Status.PAID, has_paid=True)
    return orders.select_related("product").order_by("-created_on", "-pk")


def seller_sales(seller):
    now = timezone.now()
    month_start = now - timedelta(days=30)
    orders = OrderDetail.objects.filter(
        product__seller=seller, status=OrderDetail.Status.PAID, has_paid=True
    ).annotate(sale_date=Coalesce("paid_at", "created_on"))

    totals = orders.aggregate(
        total_sales=Sum("amount", default=0),
        yearly_sales=Sum("amount", filter=Q(sale_date__gte=now - timedelta(days=365)), default=0),
        monthly_sales=Sum("amount", filter=Q(sale_date__gte=month_start), default=0),
        weekly_sales=Sum("amount", filter=Q(sale_date__gte=now - timedelta(days=7)), default=0),
    )
    return {
        **totals,
        "daily_sales_sums": list(
            orders.filter(sale_date__gte=month_start)
            .annotate(day=TruncDate("sale_date"))
            .values("day").annotate(sum=Sum("amount")).order_by("day")
        ),
        "product_sales_sums": list(
            orders.values("product_id", "product__name")
            .annotate(sum=Sum("amount")).order_by("product__name", "product_id")
        ),
    }
