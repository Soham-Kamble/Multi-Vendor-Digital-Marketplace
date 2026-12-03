from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from cloudinary.models import CloudinaryField
from .private_files import download_object_name, private_download_storage


class Product(models.Model):
    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=100)
    price = models.DecimalField(
        max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("1.00"))]
    )
    is_active = models.BooleanField(default=True)

    total_sales_amount = models.DecimalField(max_digits=20, decimal_places=2, default=0)
    total_sales = models.IntegerField(default=0)
    image = CloudinaryField("image", blank=True, null=True, folder="products")

    def __str__(self):
        return self.name


class ProductDownload(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="download_versions")
    file = models.FileField(storage=private_download_storage, upload_to=download_object_name)
    original_name = models.CharField(max_length=255)
    created_on = models.DateTimeField(auto_now_add=True)


class OrderDetail(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PAID = "PAID", "Paid"
        FAILED = "FAILED", "Failed"

    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="marketplace_orders",
    )
    customer_email = models.EmailField()
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    download_asset = models.ForeignKey(
        ProductDownload, on_delete=models.PROTECT, null=True, blank=True,
    )
    product_name_at_checkout = models.CharField(max_length=100, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    has_paid = models.BooleanField(default=False)
    created_on = models.DateTimeField(auto_now_add=True)
    updated_on = models.DateTimeField(auto_now=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    checkout_closed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    razor_order_id = models.CharField(max_length=200, db_index=True)
    razor_payment_id = models.CharField(max_length=200, null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["buyer", "-created_on", "-id"], name="owned_order_history_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["razor_order_id"],
                condition=Q(buyer__isnull=False),
                name="unique_owned_gateway_order",
            )
        ]

    @property
    def checkout_was_closed(self):
        return self.checkout_closed_at is not None and self.status == self.Status.PENDING and not self.has_paid

    @property
    def purchased_product_name(self):
        return self.product_name_at_checkout or self.product.name
