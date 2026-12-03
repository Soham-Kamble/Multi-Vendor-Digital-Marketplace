import logging

from django.db import transaction

from .models import ProductDownload


logger = logging.getLogger(__name__)


def save_listing(form, seller):
    product = form.save(commit=False)
    is_new = product._state.adding
    upload = form.cleaned_data.get("download")
    asset = None
    try:
        with transaction.atomic():
            if is_new:
                product.seller = seller
                product.save()
            else:
                product.save(update_fields=form.Meta.fields)
            if upload:
                asset = ProductDownload(product=product, original_name=upload.name)
                asset.file.save(upload.name, upload, save=False)
                asset.save()
    except Exception:
        if asset and asset.file:
            try:
                asset.file.delete(save=False)
            except OSError:
                logger.exception("Could not remove a staged product file")
        raise
    return product
