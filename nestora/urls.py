"""
URL configuration for nestora project.
"""
from django.contrib import admin as django_admin
from django.urls import path, include
from django.views.generic.base import RedirectView

urlpatterns = [
    # Favicon for browser tab
    path('favicon.ico', RedirectView.as_view(url='/static/favicon.svg', permanent=True)),

    # Django Admin Site
    path('django-admin/', django_admin.site.urls),

    # P03 REST API v1
    path('api/v1/', include('housing.api_urls')),

    # Authentication (login / logout)
    path('', include('housing.urls')),

    # Admin Workspace App
    path('admin-workspace/', include('admin_portal.urls')),

    # Convenience root redirects to Admin Workspace
    path('inventory/', RedirectView.as_view(url='/admin-workspace/inventory/', permanent=False)),
    path('bedmap/', RedirectView.as_view(url='/admin-workspace/inventory/', permanent=False)),
    path('draft/', RedirectView.as_view(url='/admin-workspace/draft/', permanent=False)),
    path('runs/', RedirectView.as_view(url='/admin-workspace/runs/', permanent=False)),
    path('reports/', RedirectView.as_view(url='/admin-workspace/reports/', permanent=False)),
    path('audit/', RedirectView.as_view(url='/admin-workspace/audit/', permanent=False)),

    # Legacy staff URLs direct to authenticated workspace views.
    path('section/applications/', RedirectView.as_view(pattern_name='admin-applications')),
    path('section/waiting/', RedirectView.as_view(pattern_name='admin-waiting-list')),

    # Student Portal App
    path('', include('student.urls')),
]
