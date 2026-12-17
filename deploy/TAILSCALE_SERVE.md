# Running Flack behind tailscale serve (no nginx)

For a tailnet-only install (for example an LXC container), `tailscale serve`
can terminate HTTPS and proxy straight to gunicorn on localhost. No nginx is
needed. Static files need a plan when DEBUG is off; see the last section.

## 1. Environment (`/etc/flack/flack.env`)

Start from `deploy/flack.env.sample` and set at least:

```bash
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=<long random value>
DJANGO_ALLOWED_HOSTS=flack.example.ts.net
CSRF_TRUSTED_ORIGINS=https://flack.example.ts.net
DJANGO_BEHIND_TLS_PROXY=True          # trust X-Forwarded-Proto from tailscale serve
GEOFENCE_TRUSTED_PROXY_COUNT=1        # real client IP from X-Forwarded-For
DJANGO_USE_X_ACCEL_REDIRECT=False     # no nginx: Django streams /media/ itself
GUNICORN_BIND=127.0.0.1:8000          # localhost only; tailscale serve is the way in
```

Keep gunicorn on `127.0.0.1`. `DJANGO_BEHIND_TLS_PROXY` makes Django trust
the `X-Forwarded-Proto` header, which is only safe when nothing but the proxy
can reach the app port.

## 2. Start the app and expose it

```bash
sudo systemctl enable --now redis-server flack-scheduler flack-web
sudo tailscale serve --bg --https=443 http://127.0.0.1:8000
tailscale serve status
```

WebSockets (`/ws/...`) pass through `tailscale serve` without extra settings.

## 3. Check it

```bash
curl -sI https://flack.example.ts.net/login/ | grep -iE 'content-security-policy|strict-transport|set-cookie'
```

You should see the CSP and HSTS headers and a `csrftoken` cookie marked
`Secure`. Log in, open a channel, and confirm messages arrive live and an
uploaded image shows in the chat.

## Static files without nginx

With `DEBUG=False`, gunicorn does not serve `/static/`. Options: put nginx
in front anyway (`deploy/nginx.conf.sample`), or serve `STATIC_ROOT` with a
small static server and point `tailscale serve` at it for the `/static/`
path, for example (check `tailscale serve --help` for your version):

```bash
sudo tailscale serve --bg --https=443 --set-path=/static /srv/flack/staticfiles
```

Uploaded media (`/media/`) always goes through Django, which checks the login
and channel access before sending the file.
