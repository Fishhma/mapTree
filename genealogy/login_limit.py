"""Ограничение попыток входа: не больше MAX_LOGIN_FAILURES неудач подряд на один логин.

Как это работает:
  • каждая неудачная попытка (сигнал user_login_failed) увеличивает счётчик логина;
  • успешный вход (user_logged_in) обнуляет его;
  • когда счётчик достиг предела, вход по этому логину закрыт даже с верным паролем —
    это проверяет LimitedModelBackend, поэтому правило действует везде, включая /admin/;
  • открыть вход может только администратор: «Попытки входа» в панели администратора
    (действие «Обнулить попытки») или команда «python manage.py unlock_login ЛОГИН».

Формы входа (сайт и админ-панель) показывают, сколько попыток осталось, и сообщение
о блокировке.
"""
from django.conf import settings
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import F
from django.dispatch import receiver
from django.utils import timezone
from django.utils.translation import gettext_lazy, ngettext

from .models import LoginAttempt


def _key(username) -> str:
    return str(username or "").strip()[:150]


def failures(username) -> int:
    row = LoginAttempt.objects.filter(username=_key(username)).first()
    return row.failures if row else 0


def is_locked(username) -> bool:
    return bool(_key(username)) and failures(username) >= settings.MAX_LOGIN_FAILURES


def unlock(username) -> bool:
    """Обнулить счётчик логина. True — если было что обнулять."""
    return LoginAttempt.objects.filter(username=_key(username), failures__gt=0).update(failures=0) > 0


@receiver(user_login_failed)
def count_failure(sender, credentials, request=None, **kwargs):
    username = _key(credentials.get("username"))
    if not username:
        return
    row, _created = LoginAttempt.objects.get_or_create(username=username)
    LoginAttempt.objects.filter(pk=row.pk).update(failures=F("failures") + 1, last_failure=timezone.now())


@receiver(user_logged_in)
def reset_on_success(sender, user, request=None, **kwargs):
    LoginAttempt.objects.filter(username=user.get_username()).update(failures=0)


class LimitedModelBackend(ModelBackend):
    """Обычная проверка логина и пароля, но заблокированный логин не входит даже с верным паролем."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(self._username_field())
        if is_locked(username):
            raise PermissionDenied          # authenticate() вернёт None и отправит user_login_failed
        return super().authenticate(request, username=username, password=password, **kwargs)

    @staticmethod
    def _username_field():
        from django.contrib.auth import get_user_model
        return get_user_model().USERNAME_FIELD


LOCKED_MESSAGE = gettext_lazy(
    "Слишком много неудачных попыток входа, поэтому вход по этому логину заблокирован. "
    "Попросите администратора сайта обнулить счётчик попыток в панели администратора — "
    "после этого снова можно будет войти.")


class LoginLimitMixin:
    """Для форм входа: сначала проверка блокировки, после ошибки — сколько попыток осталось."""

    def clean(self):
        username = self.cleaned_data.get("username")
        if is_locked(username):
            raise ValidationError(LOCKED_MESSAGE, code="locked")
        try:
            return super().clean()
        except ValidationError as error:
            if error.code != "invalid_login" or not _key(username):
                raise
            if is_locked(username):
                raise ValidationError(LOCKED_MESSAGE, code="locked") from None
            left = settings.MAX_LOGIN_FAILURES - failures(username)
            raise ValidationError([
                error,
                ValidationError(ngettext("Осталась %(n)s попытка.", "Осталось %(n)s попыток.", left) % {"n": left},
                                code="attempts_left"),
            ]) from None


class LimitedAuthenticationForm(LoginLimitMixin, AuthenticationForm):
    error_messages = {**AuthenticationForm.error_messages,
                      "invalid_login": gettext_lazy("Неверный логин или пароль.")}


class LimitedAdminAuthenticationForm(LoginLimitMixin, AdminAuthenticationForm):
    error_messages = {**AdminAuthenticationForm.error_messages,
                      "invalid_login": gettext_lazy("Неверный логин или пароль.")}
