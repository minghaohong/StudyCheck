from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.getenv("PROGRESS_PORTAL_SECRET_KEY", "local-preview-only-change-before-deploy")
DEBUG = os.getenv("PROGRESS_PORTAL_DEBUG", "0") == "1"
ALLOWED_HOSTS = [value.strip() for value in os.getenv("PROGRESS_PORTAL_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if value.strip()]
CSRF_TRUSTED_ORIGINS = [value.strip() for value in os.getenv("PROGRESS_PORTAL_CSRF_ORIGINS", "").split(",") if value.strip()]

INSTALLED_APPS = [
    "django.contrib.sessions", "django.contrib.staticfiles", "portal",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware", "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "progress_portal.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
    ]},
}]
WSGI_APPLICATION = "progress_portal.wsgi.application"
DATABASES = {}
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Hong_Kong"
USE_I18N = True
USE_TZ = True
FORCE_SCRIPT_NAME = os.getenv("PROGRESS_PORTAL_SCRIPT_NAME") or None
STATIC_URL = f"{FORCE_SCRIPT_NAME or ''}/static/"
STATIC_ROOT = BASE_DIR / "runtime" / "static"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {"staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
SESSION_COOKIE_NAME = "studycheck_progress_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
PROGRESS_REVIEW_DB = Path(os.getenv("PROGRESS_PORTAL_REVIEW_DB", BASE_DIR / "data" / "review_results.sqlite3"))
PROGRESS_LINEAGE_FILE = Path(os.getenv("PROGRESS_PORTAL_LINEAGE_FILE", BASE_DIR / "data" / "personal_episode_lineage.json"))
PROGRESS_TEACHER_LINEAGE_MODULE = Path(os.getenv("PROGRESS_PORTAL_TEACHER_LINEAGE_MODULE", "")) if os.getenv("PROGRESS_PORTAL_TEACHER_LINEAGE_MODULE") else None
