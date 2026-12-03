"""
Django settings for nestora project.
"""

from pathlib import Path
from urllib.parse import urlparse, parse_qsl
import os
import sys

# Load environment variables from .env file if present
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent.parent / '.env')
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent.parent
BACKEND_DIR = BASE_DIR / 'backend'
FRONTEND_DIR = BASE_DIR / 'frontend'

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

SECRET_KEY = 'django-insecure-2ke-u3s7%f9#zlf88u&*uj3fp^$z-zqzfk3@f@hk==(rlgo(ze'

DEBUG = True

ALLOWED_HOSTS = ['*']

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'housing',
    'student',
    'admin.apps.CustomAdminConfig',
]

MIDDLEWARE = [
    'django.middleware.gzip.GZipMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

SESSION_ENGINE = 'django.contrib.sessions.backends.signed_cookies'

AUTHENTICATION_BACKENDS = [
    'housing.auth_backend.CachedModelBackend',
]

ROOT_URLCONF = 'nestora.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [FRONTEND_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'nestora.wsgi.application'

# Database Configuration (Track P: PostgreSQL with automatic fallback)
DB_ENGINE = os.getenv('DB_ENGINE', '').lower()
DB_URL = os.getenv('DATABASE_URL', '')
USE_POSTGRES = DB_ENGINE in ('postgresql', 'postgres') or bool(DB_URL) or bool(os.getenv('POSTGRES_DB') or os.getenv('DB_NAME'))

if USE_POSTGRES:
    if DB_URL:
        tmpPostgres = urlparse(DB_URL)
        _pg_host = tmpPostgres.hostname or 'localhost'
        _pg_options = {
            'connect_timeout': 10,
            'sslmode': 'prefer' if _pg_host in ('localhost', '127.0.0.1', 'db') else 'require',
            'keepalives': 1,
            'keepalives_idle': 30,
            'keepalives_interval': 10,
            'keepalives_count': 5,
        }
        _pg_options.update(dict(parse_qsl(tmpPostgres.query)))
        DATABASES = {
            'default': {
                'ENGINE': 'django.db.backends.postgresql',
                'NAME': tmpPostgres.path.replace('/', '') or 'nestora',
                'USER': tmpPostgres.username or 'postgres',
                'PASSWORD': tmpPostgres.password or '',
                'HOST': _pg_host,
                'PORT': tmpPostgres.port or 5432,
                'CONN_MAX_AGE': 600,
                'CONN_HEALTH_CHECKS': False,
                'OPTIONS': _pg_options,
            }
        }
    else:
        _pg_host = os.getenv('POSTGRES_HOST', os.getenv('DB_HOST', 'localhost'))
        _sslmode = 'prefer' if _pg_host in ('localhost', '127.0.0.1', 'db') else 'require'
        DATABASES = {
            'default': {
                'ENGINE': 'django.db.backends.postgresql',
                'NAME': os.getenv('POSTGRES_DB', os.getenv('DB_NAME', 'nestora')),
                'USER': os.getenv('POSTGRES_USER', os.getenv('DB_USER', 'postgres')),
                'PASSWORD': os.getenv('POSTGRES_PASSWORD', os.getenv('DB_PASSWORD', '')),
                'HOST': _pg_host,
                'PORT': os.getenv('POSTGRES_PORT', os.getenv('DB_PORT', '5432')),
                'CONN_MAX_AGE': 600,
                'CONN_HEALTH_CHECKS': False,
                'OPTIONS': {
                    'connect_timeout': 10,
                    'sslmode': _sslmode,
                    'keepalives': 1,
                    'keepalives_idle': 30,
                    'keepalives_interval': 10,
                    'keepalives_count': 5,
                }
            }
        }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'nestora-memory-cache',
        'TIMEOUT': 1800,  # 30-minute hot cache for university residential inventory
    }
}

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [FRONTEND_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = 'login'

TEST_RUNNER = 'nestora.test_runner.BackendDiscoverRunner'

# Celery & Redis Configuration (Track P: Asynchronous Allocation Engine)
CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', CELERY_BROKER_URL)
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
# Run tasks eagerly during unit tests or when explicitly requested for local dev without Redis
CELERY_TASK_ALWAYS_EAGER = (
    'test' in sys.argv
    or os.getenv('CELERY_TASK_ALWAYS_EAGER', 'false').lower() in ('1', 'true', 'yes')
)
CELERY_TASK_EAGER_PROPAGATES = True

# Email & Notification Settings (M9)
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'housing@nestora.edu')
