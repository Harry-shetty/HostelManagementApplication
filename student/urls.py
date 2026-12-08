from django.urls import path
from . import views

urlpatterns = [
    path('', views.hostels_view, name='overview'),
    path('hostels/', views.hostels_view, name='hostels'),
    path('hostels/<slug:slug>/rooms/', views.hostel_rooms_view, name='hostel-rooms'),
    path('roommate/', views.roommate_view, name='roommate'),
    path('roommate/submit/', views.submit_roommate_quiz_view, name='submit-roommate-quiz'),
    path('roommate/withdraw-consent/', views.withdraw_roommate_consent_view, name='withdraw-roommate-consent'),
    path('application/', views.application_view, name='application'),
    path('application/submit/', views.submit_application_view, name='submit-application'),
    path('status/', views.status_view, name='status'),
    path('status/view/', views.status_view, name='student-status'),
    path('status/letter/', views.student_letter_view, name='student-letter'),
    path('status/letter/pdf/', views.student_letter_pdf_view, name='student-letter-pdf'),
    path('status/room-change/', views.submit_room_change_view, name='student-room-change'),
    path('hostel-change/', views.hostel_change_view, name='hostel-change'),
    path('profile/', views.profile_view, name='student-profile'),

    # APIs
    path('api/hostels/', views.api_hostels, name='api-hostels'),
    path('api/matches/<int:match_id>/save/', views.api_toggle_save_match, name='api-toggle-match'),
]

