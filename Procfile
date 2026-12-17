web: gunicorn asgi:application -c gunicorn.conf.py
scheduler: python manage.py run_scheduler
release: python manage.py migrate --noinput && python manage.py collectstatic --noinput
