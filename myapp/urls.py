from django.contrib.auth import views as auth_views
from django.urls import path
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from . import api, views

urlpatterns = [
    path('', views.index, name='index'),
    path('product/<int:id>/', views.detail, name='detail'),
    path('create-checkout-session/<int:id>/', views.create_checkout_session, name='create_checkout_session'),
    path('verify-payment/', views.verify_payment, name='verify_payment'),
    path('success/', views.payment_success_view, name='success'),
    path("payments/pending/", views.payment_pending_view, name="payment_pending"),
    path("payments/razorpay/webhook/", views.razorpay_webhook, name="razorpay_webhook"),
    path("purchases/<int:order_id>/receipt/", views.download_receipt, name="download_receipt"),
    path("purchases/<int:order_id>/", views.order_detail, name="order_detail"),
    path("purchases/<int:order_id>/close-checkout/", views.close_checkout, name="close_checkout"),
    path("purchases/<int:order_id>/check-payment/", views.check_order_payment, name="check_order_payment"),
    path("purchases/<int:order_id>/file/", views.download_product, name="download_product"),
    path('failed/', views.payment_failed_view, name='failed'),
    path('createproduct/',views.create_product, name='createproduct'),
    path('editproduct/<int:id>/',views.product_edit, name='editproduct'),
    path('delete/<int:id>/',views.product_delete, name='delete'),
    path("products/<int:id>/restore/", views.product_restore, name="product_restore"),
    path('dashboard/',views.dashboard,name='dashboard'),
    path('register/',views.register,name='register'),
    path('login/',auth_views.LoginView.as_view(template_name='myapp/login.html'),name='login'),
    path('logout/',auth_views.LogoutView.as_view(),name='logout'),
    path('invalid/',views.invalid,name='invalid'),
    path('purchases/',views.my_purchases,name='purchases'),
    path('sales/',views.sales,name='sales'),
    path("payment-handler/", views.payment_handler, name="payment_handler"),

    path('api/auth/register/', api.RegisterView.as_view()),
    path('api/auth/login/', TokenObtainPairView.as_view()),
    path('api/auth/refresh/', TokenRefreshView.as_view()),
    path('api/auth/logout/', api.LogoutView.as_view()),
    path('api/dashboard/', api.DashboardView.as_view(), name='api_dashboard'),
    path('api/products/', api.ProductListView.as_view(), name='api_products'),
    path('api/products/<int:id>/', api.ProductDetailView.as_view(), name='api_product_detail'),
    path('api/products/create/', api.ProductCreateView.as_view(), name='api_product_create'),
    path('api/products/<int:id>/edit/', api.ProductEditView.as_view(), name='api_product_edit'),
    path('api/products/<int:id>/delete/', api.ProductDeleteView.as_view(), name='api_product_delete'),
    path('api/purchases/', api.MyPurchasesView.as_view(), name='api_purchases'),
    path('api/sales/', api.SalesView.as_view(), name='api_sales'),
]
