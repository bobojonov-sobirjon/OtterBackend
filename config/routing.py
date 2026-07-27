from django.urls import path

from apps.planner.consumers import NotificationConsumer

# JWT: /ws/notifications/<access_token>/  or  /ws/notifications/?token=<access_token>
websocket_urlpatterns = [
    path("ws/notifications/<str:token>/", NotificationConsumer.as_asgi()),
    path("ws/notifications/", NotificationConsumer.as_asgi()),
]
