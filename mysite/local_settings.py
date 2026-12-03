import os

from django.core.management.utils import get_random_secret_key

from .settings import *


DEBUG = True
SECRET_KEY = os.environ.get("DJANGO_LOCAL_SECRET_KEY") or get_random_secret_key()
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.local.sqlite3",
    },
}

if not (RAZOR_KEY_ID or "").startswith("rzp_test_") or not RAZOR_SECRET_KEY:
    RAZOR_KEY_ID = None
    RAZOR_SECRET_KEY = None
RAZOR_WEBHOOK_SECRET = None
