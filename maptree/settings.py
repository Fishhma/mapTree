"""Настройки сайта mapTree (SQLite; у каждого пользователя своё древо)."""
from pathlib import Path

from .env import flag, items, load_env

BASE_DIR = Path(__file__).resolve().parent.parent

# Секреты — в файле .env (не в git; образец — .env.example). Ключ создаётся сам при первом запуске.
ENV = load_env(BASE_DIR / ".env")
SECRET_KEY = ENV["SECRET_KEY"]
DEBUG = flag(ENV.get("DEBUG"), default=True)                 # сайт локальный; для интернета — False
ALLOWED_HOSTS = items(ENV.get("ALLOWED_HOSTS"), default=["127.0.0.1", "localhost"])
# Где лежат база и media/: по умолчанию папка проекта, в Docker — подключённая папка (/data).
DATA_DIR = Path(ENV.get("DATA_DIR") or BASE_DIR)

if flag(ENV.get("HTTPS"), default=False):                    # только за прокси, который принимает HTTPS
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "genealogy",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",               # CSS и JS без отдельного веб-сервера
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",                # язык до входа: cookie или браузер
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "genealogy.middleware.LoginRequiredMiddleware",             # всё — только после входа (API — ошибка JSON)
    "genealogy.middleware.UserLanguageMiddleware",              # после входа — язык из «Аккаунта»
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "maptree.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.template.context_processors.i18n",
        "genealogy.context_processors.languages",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
WSGI_APPLICATION = "maptree.wsgi.application"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "tree"
LOGOUT_REDIRECT_URL = "login"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": DATA_DIR / "db.sqlite3"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Интерфейс: русский (исходный язык строк в коде), английский, чешский — см. genealogy/i18n.py.
# LANGUAGE_CODE должен быть "ru": строки без перевода показываются как есть (по-русски).
# Браузерам с другим языком (немецкий, словацкий…) до входа достаётся FALLBACK_LANGUAGE.
LANGUAGE_CODE = "ru"
FALLBACK_LANGUAGE = "en"
LANGUAGES = [("ru", "Русский"), ("en", "English"), ("cs", "Čeština")]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "Europe/Prague"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"                       # сюда собирает collectstatic (Docker)
# К адресу CSS/JS добавляется ?v=<хеш содержимого>: после правки браузер сразу берёт новый файл.
STORAGES = {
    # Файлы материалов: понятные имена с пробелами, повтор — «Имя (2).jpg» (genealogy/storage.py)
    "default": {"BACKEND": "genealogy.storage.ReadableNameStorage"},
    "staticfiles": {"BACKEND": "genealogy.static_version.VersionedStaticFilesStorage"},
}
# Сканы документов и фотографии источников
MEDIA_URL = "media/"
MEDIA_ROOT = DATA_DIR / "media"
DATA_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024

# Вход: после стольких неудачных попыток подряд логин блокируется, пока администратор
# не обнулит счётчик («Попытки входа» в панели администратора). genealogy/login_limit.py
MAX_LOGIN_FAILURES = 5
AUTHENTICATION_BACKENDS = ["genealogy.login_limit.LimitedModelBackend"]
