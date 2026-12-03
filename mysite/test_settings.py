import os

import dj_database_url

from .settings import *

SECRET_KEY = "marketplace-test-only-signing-key"
STORAGES = {
    **STORAGES,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    },
}

if test_database_url := os.environ.get("MARKETPLACE_TEST_DATABASE_URL"):
    DATABASES["default"] = dj_database_url.parse(test_database_url)

ALLOWED_HOSTS = ["testserver", "localhost"]
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
