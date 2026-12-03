from cloudinary.exceptions import Error as CloudinaryError
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import APIException

from .forms import validate_listing_image
from .models import OrderDetail, Product


class UserRegistrationSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(required=True)
    password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)

    class Meta:
        model = User
        fields = ["username", "email", "password"]

    def validate(self, attrs):
        user = User(username=attrs["username"], email=attrs["email"])
        try:
            validate_password(attrs["password"], user)
        except ValidationError as exc:
            raise serializers.ValidationError({"password": exc.messages}) from exc
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = [
            "id", "name", "description", "price", "seller", "total_sales",
            "total_sales_amount", "is_active",
        ]


class ImageUploadUnavailable(APIException):
    status_code = 503
    default_detail = "Image upload is temporarily unavailable."


class ProductWriteSerializer(serializers.ModelSerializer):
    image = serializers.ImageField(required=False, write_only=True, validators=[validate_listing_image])

    class Meta:
        model = Product
        fields = ["name", "description", "price", "image"]

    def save(self, **kwargs):
        try:
            with transaction.atomic():
                return super().save(**kwargs)
        except CloudinaryError as exc:
            raise ImageUploadUnavailable from exc

    def update(self, instance, validated_data):
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save(update_fields=list(validated_data))
        return instance


class OrderDetailSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="purchased_product_name", read_only=True)

    class Meta:
        model = OrderDetail
        fields = [
            "id", "product", "product_name", "customer_email", "amount", "status",
            "has_paid", "created_on",
        ]
