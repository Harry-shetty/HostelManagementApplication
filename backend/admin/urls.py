from django.urls import path
from . import views
from . import inventory_cycle_views as ic_views

urlpatterns = [
    path('', views.admin_overview, name='admin-overview'),
    path('inventory/', views.bedmap_view, name='bedmap'),
    path('inventory/manage/', ic_views.inventory_manage_view, name='inventory-manage'),
    path('inventory/hostels/save/', ic_views.inventory_hostel_save, name='inventory-hostel-save'),
    path('inventory/blocks/save/', ic_views.inventory_block_save, name='inventory-block-save'),
    path('inventory/rooms/save/', ic_views.inventory_room_save, name='inventory-room-save'),
    path('inventory/beds/save/', ic_views.inventory_bed_save, name='inventory-bed-save'),
    path('inventory/bulk-import/', ic_views.inventory_bulk_import, name='inventory-bulk-import'),
    path('cycles/', ic_views.cycles_config_view, name='admin-cycles'),
    path('documents/', ic_views.document_queue_view, name='admin-documents'),
    path('draft/', views.draft_review, name='draft'),
    path('runs/', views.runs_view, name='runs'),
    path('runs/create/', views.create_run_view, name='create-run'),
    path('runs/<str:run_id>/publish/', views.publish_run_view, name='publish-run'),
    path('reports/', views.reports_view, name='reports'),
    path('audit/', views.audit_view, name='audit'),
    path('applications/', views.applications_view, name='admin-applications'),
    path('waiting/', views.waiting_list_view, name='admin-waiting-list'),
    path('profile/', views.profile_view, name='admin-profile'),
    path('section/<str:section>/', views.placeholder_view, name='admin-placeholder'),

    # Admin APIs
    path('api/overview/live/', views.api_admin_overview_live, name='api-admin-overview-live'),
    path('api/runs/<str:run_id>/progress/', views.api_run_progress, name='api-run-progress'),
    path('api/draft/override/', views.api_draft_override, name='api-draft-override'),
    path('api/bedmap/reassign/', views.api_reassign_bed, name='api-bedmap-reassign'),
    path('api/bedmap/vacant/', views.api_get_vacant_beds, name='api-bedmap-vacant'),
    path('api/beds/<int:bed_id>/release/', views.api_release_bed_vacancy, name='api-bed-release'),
]

