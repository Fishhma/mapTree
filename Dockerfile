# Образ сайта mapTree. База и media/ лежат вне контейнера, в папке, подключённой как /data.
# Запуск и настройки — docs/admin-guide.md, раздел «Docker».
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Собирает CSS и JS, а заодно переводы .mo. Ключ нужен только на время сборки.
RUN SECRET_KEY=build python manage.py collectstatic --noinput

ENV DATA_DIR=/data HOME=/tmp
USER 1000:1000
EXPOSE 8000
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn maptree.wsgi --bind 0.0.0.0:8000 --workers 2 --threads 4 --timeout 120"]
