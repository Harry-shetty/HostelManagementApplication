from django.urls import path
from . import api_views

urlpatterns = [
    # Inventory CRUD + P04 Occupancy API
    path('inventory/hostels/', api_views.api_inventory_hostels, name='api-v1-hostels'),
    path('inventory/blocks/', api_views.api_inventory_blocks, name='api-v1-blocks'),
    path('inventory/rooms/', api_views.api_inventory_rooms, name='api-v1-rooms'),
    path('inventory/beds/', api_views.api_inventory_beds, name='api-v1-beds'),
    path('inventory/occupancy/', api_views.api_inventory_occupancy, name='api-v1-occupancy'),

    # Cycles & Allocation
    path('cycles/<str:cycle_id>/applications/', api_views.api_cycle_applications, name='api-v1-cycle-applications'),
    path('cycles/<str:cycle_id>/allocate/', api_views.api_cycle_allocate, name='api-v1-cycle-allocate'),

    # Drafts, Overrides & Approval-Gated Publish
    path('drafts/<str:run_id>/', api_views.api_draft_detail, name='api-v1-draft-detail'),
    path('drafts/<str:run_id>/override/', api_views.api_draft_override_v1, name='api-v1-draft-override'),
    path('drafts/<str:run_id>/publish/', api_views.api_draft_publish_v1, name='api-v1-draft-publish'),

    # Waiting List
    path('waitlist/', api_views.api_waitlist_list, name='api-v1-waitlist'),
]
