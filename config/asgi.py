"""
ASGI config for Otter.

HTTP + WebSocket (Channels / Daphne).
"""

import os

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import OriginValidator
from django.core.asgi import get_asgi_application
from django.conf import settings

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

django_asgi_app = get_asgi_application()

from config.routing import websocket_urlpatterns
from config.middleware.tokenauth_middleware import TokenAuthMiddleware


def _websocket_allowed_origins() -> list[str]:
    """
    Allow Nuxt frontend (ottertime.ru) to open WS on admin.ottertime.ru.
    AllowedHostsOriginValidator alone would reject cross-subdomain Origin.
    """
    origins: set[str] = set()
    for raw in getattr(settings, "CORS_ALLOWED_ORIGINS", []) or []:
        origin = str(raw).strip().strip('"').strip("'")
        if origin:
            origins.add(origin)
    for host in getattr(settings, "ALLOWED_HOSTS", []) or []:
        host = str(host).strip()
        if not host or host == "*":
            continue
        origins.add(f"https://{host}")
        origins.add(f"http://{host}")
    # Explicit frontend / local defaults
    origins.update(
        {
            "https://ottertime.ru",
            "https://www.ottertime.ru",
            "https://admin.ottertime.ru",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        }
    )
    return sorted(origins)


def get_websocket_application():
    """JWT auth + Origin allowlist (CORS / frontend domains)."""
    websocket_app = TokenAuthMiddleware(
        AuthMiddlewareStack(URLRouter(websocket_urlpatterns))
    )
    if not settings.DEBUG:
        websocket_app = OriginValidator(websocket_app, _websocket_allowed_origins())
    return websocket_app


async def websocket_application(scope, receive, send):
    """Lazy wrapper so DEBUG / settings overrides apply in tests."""
    app = get_websocket_application()
    return await app(scope, receive, send)


application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": websocket_application,
    }
)
