"""Открыть вход заблокированному логину из консоли.

Нужна, когда заблокирован сам администратор и в панель администратора не войти:
    python manage.py unlock_login ЛОГИН
    python manage.py unlock_login --all
"""
from django.core.management.base import BaseCommand, CommandError

from genealogy.login_limit import unlock
from genealogy.models import LoginAttempt


class Command(BaseCommand):
    help = "Обнулить счётчик неудачных попыток входа (открыть вход заблокированному логину)."

    def add_arguments(self, parser):
        parser.add_argument("username", nargs="?", help="Логин")
        parser.add_argument("--all", action="store_true", help="Обнулить счётчики всех логинов")

    def handle(self, username=None, all=False, **options):
        if all:
            count = LoginAttempt.objects.filter(failures__gt=0).update(failures=0)
            self.stdout.write(self.style.SUCCESS(f"Обнулено логинов: {count}."))
            return
        if not username:
            raise CommandError("Укажите логин или --all.")
        if unlock(username):
            self.stdout.write(self.style.SUCCESS(f"Вход для «{username}» снова открыт."))
        else:
            self.stdout.write(f"У «{username}» нет неудачных попыток — открывать нечего.")
