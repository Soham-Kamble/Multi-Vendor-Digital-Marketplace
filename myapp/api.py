from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken, TokenError

from .catalog import public_catalog
from .models import Product
from .reporting import buyer_orders, seller_sales
from .serializers import (
    OrderDetailSerializer,
    ProductSerializer,
    ProductWriteSerializer,
    UserRegistrationSerializer,
)


class RegisterView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = UserRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({"message": "Account created successfully"}, status=status.HTTP_201_CREATED)


class LogoutView(APIView):
    def post(self, request):
        refresh_token = request.data.get("refresh") if hasattr(request.data, "get") else None
        if not isinstance(refresh_token, str):
            return Response({"error": "Invalid token"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            token = RefreshToken(refresh_token)
            if str(token.get(api_settings.USER_ID_CLAIM)) != str(request.user.pk):
                return Response({"error": "Invalid token"}, status=status.HTTP_400_BAD_REQUEST)
            token.blacklist()
        except TokenError:
            return Response({"error": "Invalid token"}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"message": "Logged out successfully"})


class DashboardView(APIView):
    def get(self, request):
        products = Product.objects.filter(seller=request.user).order_by("-id")
        return Response(ProductSerializer(products, many=True).data)


class ProductListView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        products, _ = public_catalog(request.query_params.get("q", ""), request.query_params.get("sort", ""))
        page = Paginator(products, 20).get_page(request.query_params.get("page"))
        return Response(
            ProductSerializer(page.object_list, many=True).data,
            headers={"X-Total-Count": page.paginator.count, "X-Total-Pages": page.paginator.num_pages},
        )


class ProductDetailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, id):
        product = get_object_or_404(Product, id=id, is_active=True)
        return Response(ProductSerializer(product).data)


class ProductCreateView(APIView):
    def post(self, request):
        serializer = ProductWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(seller=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProductEditView(APIView):
    def put(self, request, id):
        product = get_object_or_404(Product, id=id, is_active=True)
        if product.seller_id != request.user.pk:
            return Response({"error": "Not authorized"}, status=status.HTTP_403_FORBIDDEN)
        serializer = ProductWriteSerializer(product, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class ProductDeleteView(APIView):
    def delete(self, request, id):
        product = get_object_or_404(Product, id=id)
        if product.seller_id != request.user.pk:
            return Response({"error": "Not authorized"}, status=status.HTTP_403_FORBIDDEN)
        Product.objects.filter(pk=product.pk).update(is_active=False)
        return Response({"message": f"{product.name} archived successfully"})


class MyPurchasesView(APIView):
    def get(self, request):
        return Response(OrderDetailSerializer(buyer_orders(request.user), many=True).data)


class SalesView(APIView):
    def get(self, request):
        sales = seller_sales(request.user)
        for entry in sales["daily_sales_sums"]:
            entry["created_on__date"] = entry.pop("day")
        return Response(sales)
