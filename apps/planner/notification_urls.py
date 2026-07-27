"""Notification REST routes (shared by /api/v1/notifications/ and /api/notifications/)."""

from django.urls import path

from .views import (
    UserNotificationDetailAPIView,
    UserNotificationListAPIView,
    UserNotificationReadAllAPIView,
    UserNotificationReadAPIView,
    UserNotificationUnreadCountAPIView,
)

urlpatterns = [
    path("", UserNotificationListAPIView.as_view(), name="notifications-list"),
    path(
        "unread-count/",
        UserNotificationUnreadCountAPIView.as_view(),
        name="notifications-unread-count",
    ),
    path(
        "read-all/",
        UserNotificationReadAllAPIView.as_view(),
        name="notifications-read-all",
    ),
    path(
        "<int:notification_id>/",
        UserNotificationDetailAPIView.as_view(),
        name="notifications-detail",
    ),
    path(
        "<int:notification_id>/read/",
        UserNotificationReadAPIView.as_view(),
        name="notifications-read",
    ),
]
