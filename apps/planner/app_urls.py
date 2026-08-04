"""Public application distribution endpoints: /api/app/..."""

from django.urls import path

from .views import MobileAppLinksAPIView, WindowsAppDownloadAPIView

urlpatterns = [
    path("windows", WindowsAppDownloadAPIView.as_view(), name="app-windows"),
    path("windows/", WindowsAppDownloadAPIView.as_view(), name="app-windows-slash"),
    path("mobile", MobileAppLinksAPIView.as_view(), name="app-mobile"),
    path("mobile/", MobileAppLinksAPIView.as_view(), name="app-mobile-slash"),
]
