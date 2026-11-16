"""
Django settings for tests.
"""

import os
import sys
import tempfile

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Artifacts are files now. Without this they would land in whatever directory the
# tests were started from; conftest gives each run its own directory underneath.
MEDIA_ROOT = os.path.join(tempfile.gettempdir(), "django-xrechnung-test-media")

# Add the project root to the Python path
sys.path.insert(0, BASE_DIR)

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = "django-test-secret-key-not-for-production"

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]

# Application definition
try:
    import filer  # noqa: F401

    _has_filer = True
except ImportError:  # pragma: no cover - depends on the installed extras
    _has_filer = False

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_xrechnung",
    # Optional: exercises the filer artifact backend when django-filer is present.
    *(["easy_thumbnails", "filer"] if _has_filer else []),
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "tests.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Database. SQLite is the default; set XRECHNUNG_TEST_DB=postgres to run the
# documented PostgreSQL matrix entry, which the concurrency tests require because
# SQLite has no real row locking. See CONTRIBUTING.md.
TEST_DATABASE_BACKEND = os.environ.get("XRECHNUNG_TEST_DB", "sqlite").lower()

if TEST_DATABASE_BACKEND in {"postgres", "postgresql"}:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("XRECHNUNG_TEST_DB_NAME", "xrechnung_test"),
            "USER": os.environ.get("XRECHNUNG_TEST_DB_USER", "xrechnung"),
            "PASSWORD": os.environ.get("XRECHNUNG_TEST_DB_PASSWORD", "xrechnung"),
            "HOST": os.environ.get("XRECHNUNG_TEST_DB_HOST", "localhost"),
            "PORT": os.environ.get("XRECHNUNG_TEST_DB_PORT", "5432"),
        }
    }
elif TEST_DATABASE_BACKEND == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }
else:
    raise ValueError(
        f"Unsupported XRECHNUNG_TEST_DB={TEST_DATABASE_BACKEND!r}. "
        "Use 'sqlite' or 'postgres'; other backends are untested."
    )

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = "/static/"

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Test-specific settings
USE_TZ = True
TESTING = True

DJANGO_XRECHNUNG = {
    "KOSIT_HOME": os.environ.get("KOSIT_HOME", ""),
    # Set KOSIT_URL to validate through one long-lived validator instead of starting
    # a process per document. See docs/how-to/install.rst.
    "KOSIT_URL": os.environ.get("KOSIT_URL", ""),
    # Set XRECHNUNG_TEST_BACKEND=python to run every validating test without Java.
    "VALIDATOR_BACKEND": os.environ.get("XRECHNUNG_TEST_BACKEND", "auto"),
    "VERAPDF_JAR": os.environ.get("VERAPDF_JAR", ""),
    "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
    "VALIDATOR_TIMEOUT": int(os.environ.get("XRECHNUNG_TEST_VALIDATOR_TIMEOUT", "60")),
}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
