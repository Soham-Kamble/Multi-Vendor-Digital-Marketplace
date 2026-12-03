from django.db.models import Q

from .models import Product


PRODUCT_SORTS = {
    "price_low": ("price", "-id"),
    "price_high": ("-price", "-id"),
    "newest": ("-id",),
}


def public_catalog(term, sort):
    term = term.strip()[:100]
    listings = Product.objects.filter(is_active=True)
    if term:
        listings = listings.filter(Q(name__icontains=term) | Q(description__icontains=term))
    return listings.order_by(*PRODUCT_SORTS.get(sort, PRODUCT_SORTS["newest"])), term
