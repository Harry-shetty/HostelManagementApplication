"""
Real-time cross-module synchronization signals for Nestora.
Keeps denormalized Hostel bed/occupancy counters and view caches
automatically synced across Student Portal, Admin Workspace, and REST APIs.
"""
from django.core.cache import cache
from django.db.models import Count, Q
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import (
    AllocationRecord,
    AllocationRun,
    Application,
    Bed,
    Block,
    Hostel,
    Notification,
    Override,
    Room,
    RoommateProfile,
    WaitlistEntry,
)


def sync_hostel_bed_metrics(hostel_id: int) -> None:
    """Recompute a Hostel's live total_beds, beds_available, and occupancy_percent from Bed rows."""
    if not hostel_id:
        return
    agg = Bed.objects.filter(room__hostel_id=hostel_id).aggregate(
        total=Count('id'),
        available=Count('id', filter=Q(status='available')),
        occupied=Count('id', filter=Q(status='occupied')),
    )
    total = agg['total'] or 0
    if total == 0:
        return
    available = agg['available'] or 0
    occupied = agg['occupied'] or 0
    occupancy_pct = round((occupied / total) * 100)
    Hostel.objects.filter(pk=hostel_id).update(
        total_beds=total,
        beds_available=available,
        occupancy_percent=occupancy_pct,
    )


DATA_CACHE_KEYS = (
    'admin_overview_live_snapshot',
    'admin_reports_snapshot',
    'all_hostels_list',
    'cedar_house_full_inventory',
    'admin_runs_list',
    'draft_review_payload',
    'global_vacant_beds',
    'vacant_beds_Floor_1',
    'vacant_beds_Floor_2',
    'vacant_beds_Floor_3',
    'recent_notifications',
    'active_allocation_cycle',
    'student_bedmap_hostels',
)


def clear_data_caches(hostel_id=None):
    """Invalidate view/data caches without evicting cached_auth_user_* entries."""
    cache.delete_many(DATA_CACHE_KEYS)
    if hostel_id:
        cache.delete(f"student_bedmap_rooms_{hostel_id}")
        cache.delete(f"bedmap_hostel_inventory_{hostel_id}")


@receiver(post_save, sender=Bed)
@receiver(post_delete, sender=Bed)
def on_bed_changed(sender, instance, **kwargs):
    hostel_id = None
    try:
        hostel_id = instance.room.hostel_id if instance.room_id else None
        if hostel_id:
            sync_hostel_bed_metrics(hostel_id)
    except Exception:
        pass
    clear_data_caches(hostel_id=hostel_id)


@receiver(post_save, sender=Room)
@receiver(post_delete, sender=Room)
@receiver(post_save, sender=Block)
@receiver(post_delete, sender=Block)
@receiver(post_save, sender=Hostel)
@receiver(post_delete, sender=Hostel)
@receiver(post_save, sender=Application)
@receiver(post_delete, sender=Application)
@receiver(post_save, sender=AllocationRun)
@receiver(post_delete, sender=AllocationRun)
@receiver(post_save, sender=AllocationRecord)
@receiver(post_delete, sender=AllocationRecord)
@receiver(post_save, sender=Override)
@receiver(post_save, sender=WaitlistEntry)
@receiver(post_delete, sender=WaitlistEntry)
@receiver(post_save, sender=Notification)
@receiver(post_delete, sender=Notification)
@receiver(post_save, sender=RoommateProfile)
@receiver(post_delete, sender=RoommateProfile)
def on_housing_entity_changed(sender, instance=None, **kwargs):
    hostel_id = getattr(instance, 'hostel_id', None) or (instance.pk if sender is Hostel else None)
    clear_data_caches(hostel_id=hostel_id)
