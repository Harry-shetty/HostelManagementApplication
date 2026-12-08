from django.urls import path
from . import views

urlpatterns = [
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('signup/', views.signup_view, name='signup'),
    path('register/', views.signup_view, name='register'),
    path('application/documents/<int:application_id>/', views.application_document, name='application-document'),
]
