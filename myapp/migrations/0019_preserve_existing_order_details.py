from decimal import Decimal

from django.db import migrations, models
from django.db.models.functions import Coalesce


def preserve_existing_order_details(apps, schema_editor):
    order = apps.get_model("myapp", "OrderDetail")
    product = apps.get_model("myapp", "Product")
    database = schema_editor.connection.alias
    product_name = product.objects.using(database).filter(pk=models.OuterRef("product_id")).values("name")[:1]
    orders = order.objects.using(database)
    orders.update(product_name_at_checkout=models.Subquery(product_name))
    orders.filter(has_paid=True).exclude(status="PAID").update(status="PAID")

    totals = (
        orders.filter(product_id=models.OuterRef("pk"), has_paid=True, status="PAID")
        .values("product_id").annotate(sales=models.Count("id"), revenue=models.Sum("amount"))
    )
    product.objects.using(database).update(
        total_sales=Coalesce(models.Subquery(totals.values("sales")), 0),
        total_sales_amount=Coalesce(models.Subquery(totals.values("revenue")), Decimal("0.00")),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("myapp", "0018_orderdetail_buyer_orderdetail_paid_at_and_more"),
    ]

    operations = [
        migrations.RunPython(preserve_existing_order_details, migrations.RunPython.noop),
    ]
