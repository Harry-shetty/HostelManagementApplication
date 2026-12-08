from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models.functions import Concat
from django.http import Http404

from housing.decorators import _get_user_role
from housing.models import AllocationRecord, AllocationRun, Application, AuditLog, Bed, Override
from housing.services.allocation_engine import _gender_compatible, _infer_applicant_gender, _infer_bed_gender_policy


def bed_for_label(label):
    parts = [part.strip() for part in label.split('·', 2)]
    if len(parts) < 2 or not all(parts[:2]):
        return None
    hostel_name, bed_code = parts[:2]
    beds = Bed.objects.select_related('room__hostel').alias(
        bed_code=Concat('room__room_number', 'bed_letter'),
    ).filter(bed_code__iexact=bed_code)
    matches = list(beds.filter(room__hostel__name__iexact=hostel_name)[:2])
    if not matches:
        matches = list(beds.filter(room__hostel__name__istartswith=f'{hostel_name} ')[:2])
    return matches[0] if len(matches) == 1 else None


@transaction.atomic
def override_draft_assignment(record, new_bed, *, user, reason, label=None):
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError('A mandatory override reason is required.')

    run = AllocationRun.objects.select_for_update().get(pk=record.run_id)
    if run.status == 'published':
        raise ValidationError('Published allocation runs are immutable and cannot be overridden.')
    record = AllocationRecord.objects.select_related('student', 'bed__room__hostel').get(pk=record.pk)
    old_bed = record.bed
    if not user.is_superuser:
        role = _get_user_role(user)
        if role not in ('warden', 'chief_warden', 'sys_admin', 'admin'):
            raise PermissionDenied('This role cannot override draft assignments.')
        if role == 'warden':
            hostel_id = user.profile.assigned_hostel_id
            if not old_bed or old_bed.room.hostel_id != hostel_id or new_bed.room.hostel_id != hostel_id:
                raise PermissionDenied('Wardens can override beds in their own hostel.')

    new_bed = Bed.objects.select_related('room__block', 'room__hostel').filter(pk=new_bed.pk).first()
    if new_bed is None:
        raise Http404('The target bed is no longer in inventory.')
    if (
        new_bed.status not in ('available', 'accessible')
        or new_bed.assigned_student_id is not None
        or run.records.filter(bed=new_bed).exclude(pk=record.pk).exists()
        or new_bed.room.status != 'active'
        or not new_bed.room.hostel.is_active
        or (new_bed.room.block_id and not new_bed.room.block.is_active)
    ):
        raise ValidationError('Capacity check failed. Choose an active, vacant bed.')
    application = Application.objects.filter(student=record.student, cycle_id=run.cycle_id).order_by('-created_at').first()
    if application and application.accessibility_required and not (new_bed.is_accessible or new_bed.room.is_accessible):
        raise ValidationError('Accessibility check failed. This student requires an accessible bed.')
    if not _gender_compatible(_infer_applicant_gender(record.student, application), _infer_bed_gender_policy(new_bed)):
        raise ValidationError('Gender policy check failed. Choose a compatible room.')

    old_label = record.assigned_bed_label
    record.bed = new_bed
    record.assigned_bed_label = label or f'{new_bed.room.hostel.name} · {new_bed.room.room_number}{new_bed.bed_letter}'
    record.override_reason = reason.strip()
    record.is_overridden = True
    record.status = 'clear'
    record.save()
    override = Override.objects.create(
        assignment=record, old_bed=old_bed, new_bed=new_bed, reason=record.override_reason, overridden_by=user,
    )
    AuditLog.objects.create(
        action=f'Override: {record.student.name} moved from {old_label} to {record.assigned_bed_label}'[:250],
        actor=user.get_full_name() or user.username,
        entity_type='Override',
        entity_id=str(override.pk),
        before_state={'bed_id': old_bed.pk if old_bed else None},
        after_state={'bed_id': new_bed.pk, 'reason': record.override_reason},
    )
    return record, override
