"""
URL configuration for Safed project.
Includes API versioning (v1).
"""
from django.contrib import admin
from django.urls import path, include, re_path
from django.views.static import serve
from django.conf import settings
from django.conf.urls.static import static
from rest_framework import permissions
from drf_spectacular.views import (
    SpectacularAPIView, 
    SpectacularRedocView, 
    SpectacularSwaggerView
)

from config.spectacular.schema_views import custom_schema_view


# API v1 URLs
api_v1_patterns = [
    path('', include(('apps.accounts.urls', 'accounts'), namespace='accounts')),
    path('', include(('apps.planner.urls', 'planner'), namespace='planner')),
    path('', include(('apps.billing.urls', 'billing'), namespace='billing')),
    path('mobile/', include(('apps.billing.mobile_urls', 'billing_mobile'), namespace='billing_mobile')),
]

urlpatterns = [
    # Admin
    path('admin/', admin.site.urls),
    
    # API Documentation
    path('schema/', custom_schema_view, name='schema'),
    path(
        'schema-original/', 
        SpectacularAPIView.as_view(
            authentication_classes=[], 
            permission_classes=[permissions.AllowAny]
        ), 
        name='schema-original'
    ),
    path(
        'docs/', 
        SpectacularSwaggerView.as_view(
            url_name='schema', 
            authentication_classes=[], 
            permission_classes=[permissions.AllowAny]
        ), 
        name='swagger-ui'
    ),
    path(
        'redoc/', 
        SpectacularRedocView.as_view(
            url_name='schema', 
            authentication_classes=[], 
            permission_classes=[permissions.AllowAny]
        ), 
        name='redoc'
    ),
    
    # API v1 (versioned)
    path('api/v1/', include((api_v1_patterns, 'api_v1'), namespace='v1')),
    # Spec alias: /api/notifications/  (== /api/v1/notifications/)
    path(
        'api/notifications/',
        include(('apps.planner.notification_urls', 'notifications_api')),
    ),
    # Public app distribution (Windows installer + mobile stores)
    path(
        'api/app/',
        include(('apps.planner.app_urls', 'app_distribution')),
    ),
]

# Static and Media files
urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
urlpatterns += [
    re_path(
        r"^media/(?P<path>.*)$", 
        serve, 
        {"document_root": settings.MEDIA_ROOT}
    ),
]
