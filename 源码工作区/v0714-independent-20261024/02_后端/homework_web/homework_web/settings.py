import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_flag(name: str, default: bool = False) -> bool:
    fallback = "true" if default else "false"
    return os.getenv(name, fallback).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [value.strip() for value in os.getenv(name, default).split(",") if value.strip()]


DEBUG = env_flag("DJANGO_DEBUG", False)
SECRET_KEY = os.getenv(
    "DJANGO_SECRET_KEY",
    "django-insecure-local-development-only-change-me",
).strip()
if not DEBUG and SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set in production")

ALLOWED_HOSTS = [
    *env_list("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver")
]
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")
CSRF_FAILURE_VIEW = "accounts.views.csrf_failure"
if not DEBUG and not ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must contain at least one host")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts.apps.AccountsConfig",
    "dashboard.apps.DashboardConfig",
    "collab_console.apps.CollabConsoleConfig",
    # ==== doubao grade_statistics begin ====
    "grade_statistics.apps.GradeStatisticsConfig",
    # ==== doubao grade_statistics end ====
    "telemetry.apps.TelemetryConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # 作业正文动辄几十万字符，压缩后能把下发体积再降一个数量级。
    # 只对声明 Accept-Encoding: gzip 的客户端生效，未声明的不受影响。
    "django.middleware.gzip.GZipMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # SC-01b：只读教师写拦截（需 request.user，挂在认证中间件之后）。
    "dashboard.middleware.ReadOnlyTeacherMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "homework_web.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "accounts.context_processors.readonly_flag",
            ],
        },
    },
]

WSGI_APPLICATION = "homework_web.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": Path(os.getenv("DJANGO_DATABASE_PATH", BASE_DIR / "db.sqlite3")),
        # M7(SC-06): busy_timeout（秒）。Django 的 sqlite3 后端把 OPTIONS
        # 的 timeout 原样传给 sqlite3.connect，即 busy timeout。
        "OPTIONS": {"timeout": 30},
    }
}

# M7(SC-06): SQLite WAL。journal_mode 是按库文件持久化的 PRAGMA，
# Django 的 sqlite3 OPTIONS 里没有对应的键，只能在建连时执行；
# 已是 WAL 的库上重复执行是空操作。busy_timeout 在此再显式设一次，
# 与 OPTIONS 的 timeout=30 保持一致（毫秒）。
from django.db.backends.signals import connection_created


def _enable_sqlite_wal(*, sender, connection, **kwargs) -> None:
    if connection.vendor != "sqlite":
        return
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA busy_timeout = 30000;")


connection_created.connect(_enable_sqlite_wal)

REVIEW_DATABASE_PATH = Path(
    os.getenv("REVIEW_DATABASE_PATH", BASE_DIR.parent / "data" / "review_results.db")
)
PERSONAL_LINEAGE_MANIFEST_PATH = Path(
    os.getenv("PERSONAL_LINEAGE_MANIFEST_PATH", REVIEW_DATABASE_PATH.parent / "personal_episode_lineage.json")
)
PERSONAL_LINEAGE_SCHEDULE_PATH = Path(
    os.getenv("PERSONAL_LINEAGE_SCHEDULE_PATH", REVIEW_DATABASE_PATH.parent / "personal_episode_schedule.sqlite3")
)
PERSONAL_HOMEWORK_BASELINE_PATH = Path(
    os.getenv("PERSONAL_HOMEWORK_BASELINE_PATH", REVIEW_DATABASE_PATH.parent / "personal_homework_baseline.json")
)
SUBMISSION_FILES_DIR = Path(
    os.getenv("SUBMISSION_FILES_DIR", REVIEW_DATABASE_PATH.parent / "submission_files")
)
COLLAB_UPLOAD_DIR = Path(
    os.getenv("COLLAB_UPLOAD_DIR", BASE_DIR.parent / "incoming" / "collaboration")
)
COLLAB_UPLOAD_MAX_BYTES = int(os.getenv("COLLAB_UPLOAD_MAX_BYTES", str(20 * 1024 * 1024)))
COLLAB_ALLOWED_UPLOADERS = set(
    env_list("COLLAB_ALLOWED_UPLOADERS", "廖一涵,张艺钟,洪铭浩,黄恩琪,冯思语")
)
UPDATES_MANIFEST_PATH = Path(
    os.getenv("UPDATES_MANIFEST_PATH", BASE_DIR.parent / "updates" / "updates_manifest.json")
)
UPDATES_FILES_DIR = Path(
    os.getenv("UPDATES_FILES_DIR", BASE_DIR.parent / "updates")
)
OPS_STATUS_DIR = Path(
    os.getenv("OPS_STATUS_DIR", BASE_DIR.parent.parent.parent / "studycheck-mech" / "runtime-v2")
)
OPS_RELEASE_MANAGER_PATH = os.getenv("OPS_RELEASE_MANAGER_PATH", "").strip()
OPS_RUNNER_TIMEOUT = int(os.getenv("OPS_RUNNER_TIMEOUT", "900"))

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

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"

USE_I18N = True
USE_TZ = True

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
FORCE_HTTPS = env_flag("DJANGO_FORCE_HTTPS", False)
SECURE_SSL_REDIRECT = FORCE_HTTPS
SESSION_COOKIE_SECURE = FORCE_HTTPS
CSRF_COOKIE_SECURE = FORCE_HTTPS
SECURE_HSTS_SECONDS = 31536000 if FORCE_HTTPS else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = FORCE_HTTPS
SECURE_CONTENT_TYPE_NOSNIFF = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = Path(os.getenv("DJANGO_STATIC_ROOT", BASE_DIR / "staticfiles"))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard-home"
LOGOUT_REDIRECT_URL = "login"

# SC-01b：登录失败锁定（django-axes 等效实现）。
AUTHENTICATION_BACKENDS = ["accounts.backends.LockoutBackend"]
LOGIN_LOCKOUT_MAX_FAILURES = int(os.getenv("LOGIN_LOCKOUT_MAX_FAILURES", "5"))
LOGIN_LOCKOUT_MINUTES = int(os.getenv("LOGIN_LOCKOUT_MINUTES", "15"))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# M5(SC-04b): 客户端错误回传。令牌值只走环境变量 TELEMETRY_API_TOKEN，
# 在视图里每次请求现读（便于测试与轮换），不进 settings、不进代码。
TELEMETRY_RETENTION_DAYS = int(os.getenv("TELEMETRY_RETENTION_DAYS", "90"))
TELEMETRY_MAX_EVENTS_PER_HOUR = int(os.getenv("TELEMETRY_MAX_EVENTS_PER_HOUR", "30"))
TELEMETRY_MAX_BATCH_EVENTS = int(os.getenv("TELEMETRY_MAX_BATCH_EVENTS", "50"))
TELEMETRY_MAX_LOG_PACKAGE_BYTES = int(os.getenv("TELEMETRY_MAX_LOG_PACKAGE_BYTES", str(5 * 1024 * 1024)))
TELEMETRY_LOG_PACKAGES_DIR = Path(
    os.getenv("TELEMETRY_LOG_PACKAGES_DIR", BASE_DIR.parent / "data" / "telemetry_log_packages")
)
