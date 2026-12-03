from django.contrib import admin

from .models import OrderDetail, Product


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "seller", "price", "is_active")
    list_filter = ("is_active",)
    readonly_fields = ("total_sales", "total_sales_amount")


@admin.register(OrderDetail)
class OrderDetailAdmin(admin.ModelAdmin):
    list_display = ("id", "product", "buyer", "amount", "status", "created_on")
    list_filter = ("status",)
    readonly_fields = (
        "buyer", "customer_email", "product", "product_name_at_checkout", "amount",
        "has_paid", "created_on", "updated_on", "paid_at", "status", "razor_order_id",
        "razor_payment_id", "download_asset",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
