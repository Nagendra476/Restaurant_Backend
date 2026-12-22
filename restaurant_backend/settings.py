"""
Django settings for restaurant_backend project.
"""

from pathlib import Path
import os
import ssl
import certifi
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get(
    'SECRET_KEY',
    'django-insecure-r0i)3$b&_pun5h$obu8k_xw7a8ve#osvq5qby=ry-rx&w%270q'
)

DEBUG = os.environ.get('DEBUG', 'False').lower() in ('true', '1', 'yes')

ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', '*').split(',')


# ========================
# APPLICATIONS
# ========================
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'corsheaders',  # ✅ CORS
    'rest_framework.authtoken',
    'api',
]


# ========================
# MIDDLEWARE (FIXED ORDER)
# ========================
MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',  # ✅ MUST BE FIRST
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]


ROOT_URLCONF = 'restaurant_backend.urls'


TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'restaurant_backend.wsgi.application'


# ========================
# DATABASE (TiDB Cloud Only)
# ========================
DB_ENGINE = os.environ.get("DB_ENGINE", "tidb").strip().lower()
if DB_ENGINE != "tidb":
    raise ImproperlyConfigured(
        f"Unsupported DB_ENGINE='{DB_ENGINE}'. TiDB Cloud (DB_ENGINE=tidb) is the only configured application database."
    )

TIDB_HOST = os.environ.get("TIDB_HOST", "").strip()
TIDB_PORT = os.environ.get("TIDB_PORT", "4000").strip()
TIDB_USER = os.environ.get("TIDB_USER", "").strip()
TIDB_PASSWORD = os.environ.get("TIDB_PASSWORD", "")
TIDB_NAME = os.environ.get("TIDB_NAME", "bookmyorder").strip()

missing_tidb = [
    key
    for key, val in (
        ("TIDB_HOST", TIDB_HOST),
        ("TIDB_USER", TIDB_USER),
        ("TIDB_PASSWORD", TIDB_PASSWORD),
        ("TIDB_NAME", TIDB_NAME),
    )
    if not val
]
if missing_tidb:
    raise ImproperlyConfigured(
        f"Missing required TiDB environment variable(s): {', '.join(missing_tidb)}. "
        "TiDB Cloud connection cannot start without valid credentials."
    )

TIDB_SSL_ENABLED = os.environ.get("TIDB_SSL", "true").lower() in ("true", "1", "yes")
if not TIDB_SSL_ENABLED:
    raise ImproperlyConfigured("TIDB_SSL must be enabled (true) for TiDB Cloud.")

TIDB_CA_PATH = os.environ.get("TIDB_CA_PATH", "").strip() or certifi.where()

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": TIDB_NAME,
        "USER": TIDB_USER,
        "PASSWORD": TIDB_PASSWORD,
        "HOST": TIDB_HOST,
        "PORT": TIDB_PORT,
        "CONN_MAX_AGE": 600,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {
            "charset": "utf8mb4",
            "connect_timeout": int(os.environ.get("TIDB_CONNECT_TIMEOUT", "25")),
            "read_timeout": int(os.environ.get("TIDB_READ_TIMEOUT", "30")),
            "write_timeout": int(os.environ.get("TIDB_WRITE_TIMEOUT", "30")),
            "ssl": {
                "ca": TIDB_CA_PATH,
                "check_hostname": True,
                "verify_mode": ssl.CERT_REQUIRED,
            },
        },
    }
}


# ========================
# PASSWORD VALIDATION
# ========================
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# ========================
# INTERNATIONALIZATION
# ========================
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True


AUTH_USER_MODEL = 'api.User'


# ========================
# STATIC & MEDIA
# ========================
STATIC_URL = 'static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')


# ========================
# ✅ CORS FIX (IMPORTANT)
# ========================

# Allow your frontend (Vercel)
CORS_ALLOWED_ORIGINS = [
    "https://food-delivery-mbcx.vercel.app",
]

# (optional) allow all (keep for testing)
CORS_ALLOW_ALL_ORIGINS = True

# Allow credentials (for login/auth)
CORS_ALLOW_CREDENTIALS = True

# Allowed headers
CORS_ALLOW_HEADERS = [
    'content-type',
    'authorization',
]

# Allowed methods
CORS_ALLOW_METHODS = [
    'GET',
    'POST',
    'PUT',
    'PATCH',
    'DELETE',
    'OPTIONS',
]

# CSRF fix for production (Render + Vercel)
CSRF_TRUSTED_ORIGINS = [
    "https://food-delivery-mbcx.vercel.app",
]


# ========================
# DEFAULT PK
# ========================
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# ========================
# DRF
# ========================
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.TokenAuthentication',
    ]
}

# ========================
# AI CONFIGURATION
# ========================
AI_PROVIDER = os.environ.get('AI_PROVIDER', 'gemini')
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-2.5-flash')

# ========================
# RAZORPAY CONFIGURATION
# ========================
RAZORPAY_KEY_ID = os.environ.get('RAZORPAY_KEY_ID', '').strip()
RAZORPAY_KEY_SECRET = os.environ.get('RAZORPAY_KEY_SECRET', '').strip()

