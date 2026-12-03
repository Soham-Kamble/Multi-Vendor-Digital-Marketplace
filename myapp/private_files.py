from uuid import uuid4

from django.conf import settings
from django.core.files.storage import FileSystemStorage


class PrivateFileStorage(FileSystemStorage):
    def url(self, name):
        raise ValueError("Private files can only be delivered through an order.")


def private_download_storage():
    return PrivateFileStorage(location=settings.PRIVATE_DOWNLOAD_ROOT, file_permissions_mode=0o600)


def download_object_name(instance, filename):
    return f"assets/{uuid4().hex}"
