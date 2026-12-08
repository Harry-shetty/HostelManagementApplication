from datetime import timedelta
from typing import Optional

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from housing.models import Application, ApplicationPreference, AuditLog, Bed, WaitlistEntry
from housing.services.allocation_engine import (
    _gender_compatible,
    _infer_applicant_gender,
    _infer_bed_gender_policy,
)


def waitlist_for_hostel(entries, hostel):
    if hostel is None:
        return entries.none()
    preferences = ApplicationPreference.objects.filter(
        application__student_id=OuterRef('student_id'), application__cycle_id=OuterRef('cycle_id'),
        hostel=hostel,
    )
    return entries.filter(Q(Exists(preferences)) | Q(offer_bed_label__startswith=f'{hostel.name} · '))


def _is_entry_compatible_with_bed(entry: WaitlistEntry, bed: Bed, require_room_type_match: bool = True) -> bool:
    student = entry.student
    app = Application.objects.filter(student=student).order_by('-created_at').first()

    # Hard constraint 1: Accessibility
    needs_acc = bool(app.accessibility_required) if app else ('accessible' in (entry.room_type_preference or '').lower())
    bed_acc = bool(bed.is_accessible or bed.room.is_accessible)
    if needs_acc and not bed_acc:
        return False

    # Hard constraint 2: Gender policy
    app_gender = _infer_applicant_gender(student, app)
    bed_policy = _infer_bed_gender_policy(bed)
    if not _gender_compatible(app_gender, bed_policy):
        return False

    # Soft/preference check: Room type
    if require_room_type_match and entry.room_type_preference:
        pref_rt = entry.room_type_preference.split()[0].lower()
        bed_rt = (bed.room.room_type or '').lower()
        if pref_rt not in ('any', 'flexible', 'ground') and pref_rt not in bed_rt and bed_rt not in pref_rt:
            return False

    return True


def promote_waitlist_for_bed(
    bed: Bed,
    actor_name: str = 'System',
    expiry_hours: int = 48,
) -> Optional[WaitlistEntry]:
    """
    Automatic Waiting-List Promotion (P03 M8):
    When a bed becomes vacant, finds the highest-priority compatible WaitlistEntry
    (respecting accessibility, gender policy, and room-type preference), reserves the bed,
    dispatches an offer with an expiry window, and records an immutable AuditLog entry.
    """
    if bed.status != 'available' or bed.room.status != 'active' or not bed.room.hostel.is_active:
        return None

    candidates = list(
        WaitlistEntry.objects
        .filter(status='active')
        .select_related('student', 'cycle')
        .order_by('tier', 'position', '-priority_points', 'queued_at')
    )
    if not candidates:
        return None

    # Pass 1: exact room-type match + hard constraints; Pass 2: hard constraints only
    chosen = None
    for strict_rt in (True, False):
        for entry in candidates:
            if _is_entry_compatible_with_bed(entry, bed, require_room_type_match=strict_rt):
                chosen = entry
                break
        if chosen:
            break

    if not chosen:
        return None

    now = timezone.now()
    expires_at = now + timedelta(hours=expiry_hours)
    bed_label = f"{bed.room.hostel.name} · {bed.room.room_number}{bed.bed_letter}"

    with transaction.atomic():
        before_entry = {'status': chosen.status, 'offer_bed_label': chosen.offer_bed_label}
        chosen.status = 'offered'
        chosen.offer_bed_label = bed_label
        chosen.offer_expires_at = expires_at
        chosen.save(update_fields=['status', 'offer_bed_label', 'offer_expires_at'])

        bed.status = 'reserved'
        bed.assigned_student = None
        bed.notes = f"Reserved for waitlist offer to {chosen.student.name} (expires {expires_at:%d %b %H:%M})"
        bed.save(update_fields=['status', 'assigned_student', 'notes'])

        AuditLog.objects.create(
            action=(
                f"Auto-promoted waitlist #{chosen.position} {chosen.student.name} ({chosen.student.student_id}) "
                f"with offer for vacant bed {bed_label} (expires in {expiry_hours}h)"
            ),
            actor=actor_name,
            entity_type='WaitlistEntry',
            entity_id=str(chosen.id),
            before_state=before_entry,
            after_state={
                'status': 'offered',
                'offer_bed_label': bed_label,
                'offer_expires_at': expires_at.isoformat(),
                'bed_id': bed.id,
            },
        )

    try:
        from housing.services.notifications import notify_event
        notify_event(
            event_type='waitlist_promotion',
            title=f"Waitlist Offer: {bed_label}",
            message=f"You have been promoted for {bed_label}. Offer expires in {expiry_hours} hours.",
            recipient_email=chosen.student.email,
            recipient_phone=chosen.student.phone,
            icon='spark',
        )
    except Exception:
        pass

    return chosen


def release_bed_and_promote(
    bed: Bed,
    actor_name: str = 'System',
    reason: str = 'Vacancy released',
    expiry_hours: int = 48,
) -> Optional[WaitlistEntry]:
    """
    Releases an occupied/reserved bed (e.g. cancellation, withdrawal, or room-change release)
    and immediately triggers automatic waitlist promotion for the vacated bed.
    """
    with transaction.atomic():
        prev_student = bed.assigned_student.student_id if bed.assigned_student_id else None
        bed.status = 'available'
        bed.assigned_student = None
        bed.notes = reason
        bed.save(update_fields=['status', 'assigned_student', 'notes'])

        AuditLog.objects.create(
            action=f"Bed {bed.room.hostel.name} · {bed.room.room_number}{bed.bed_letter} vacated ({reason})",
            actor=actor_name,
            entity_type='Bed',
            entity_id=str(bed.id),
            before_state={'assigned_student': prev_student},
            after_state={'status': 'available', 'assigned_student': None},
        )

    return promote_waitlist_for_bed(bed, actor_name=actor_name, expiry_hours=expiry_hours)
