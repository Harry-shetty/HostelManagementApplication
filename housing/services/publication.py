import hashlib
import re

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from housing.models import AllocationApproval, AllocationLetter, AllocationRun, Application, AuditLog, Bed, Hostel, WaitlistEntry
from housing.decorators import _get_user_role


def assignment_details(record):
    if record.bed_id:
        room = record.bed.room
        return room.hostel, room.room_number, record.bed.bed_letter, room.room_type

    # Older draft records can have a hostel and bed label without a foreign key.
    hostel_name, separator, location = record.assigned_bed_label.partition('·')
    match = re.fullmatch(r'(\S+?)\s*([A-Za-z])', location.strip()) if separator else None
    if not match:
        return None
    hostel_name = hostel_name.strip()
    hostel = Hostel.objects.filter(name__iexact=hostel_name).first()
    if hostel is None:
        matches = list(Hostel.objects.filter(name__istartswith=f'{hostel_name} ')[:2])
        if len(matches) != 1:
            return None
        hostel = matches[0]
    room_number, bed_letter = match.groups()
    bed = Bed.objects.filter(
        room__hostel=hostel, room__room_number=room_number, bed_letter__iexact=bed_letter,
    ).select_related('room').first()
    return hostel, room_number, bed_letter.upper(), bed.room.room_type if bed else ''


def letter_values(record, application, details, issued_at, move_in_date=''):
    hostel, room_number, bed_letter, room_type = details
    return {
        'letter_id': f'LTR-{record.run_id:X}-{record.student_id:X}',
        'hostel_name': hostel.name,
        'room_number': room_number,
        'bed_letter': bed_letter,
        'room_type': room_type,
        'fee_category': application.fee_category if application else '',
        'academic_year': record.run.cycle.academic_year if record.run.cycle_id else (
            application.academic_year if application else ''
        ),
        'move_in_date': move_in_date,
        'generated_at': issued_at,
    }


@transaction.atomic
def publish_allocation(run, *, user, notes, role, move_in_date=''):
    if not isinstance(notes, str) or not notes.strip():
        raise ValidationError('Enter approval notes before publishing.')
    if not isinstance(role, str) or not role.strip() or len(role.strip()) > 80:
        raise ValidationError('Enter an approving role of up to 80 characters.')
    if move_in_date:
        try:
            move_in_date = parse_date(move_in_date).strftime('%d %B %Y')
        except (AttributeError, TypeError, ValueError) as error:
            raise ValidationError('Enter a valid move-in date in YYYY-MM-DD format.') from error

    run = AllocationRun.objects.select_for_update().get(pk=run.pk)
    if run.status == 'published':
        raise ValidationError('This allocation run is already published.')
    if run.validation_status != 'Passed':
        raise ValidationError('Wait for the allocation run to complete validation before publishing.')

    records = list(run.records.select_related('bed__room__hostel'))
    if not user.is_superuser:
        role_name = _get_user_role(user)
        if role_name not in ('warden', 'chief_warden', 'sys_admin', 'admin'):
            raise PermissionDenied('This role cannot publish allocation runs.')
        if role_name == 'warden':
            hostel_id = user.profile.assigned_hostel_id
            if (
                not hostel_id or not records or run.parameters.get('waitlisted_student_ids')
                or any(not record.bed_id or record.bed.room.hostel_id != hostel_id for record in records)
            ):
                raise PermissionDenied('A chief warden must publish this run.')

    beds = Bed.objects.select_for_update().filter(
        pk__in=[record.bed_id for record in records if record.bed_id],
    ).order_by('pk')
    locked_beds = {bed.pk: bed for bed in beds}
    applications = Application.objects.filter(cycle_id=run.cycle_id)
    assigned_apps = {
        app.student_id: app
        for app in applications.filter(student_id__in=[record.student_id for record in records])
        .order_by('created_at', 'pk')
    }
    actor = user.get_full_name() or user.username
    now = timezone.now()
    signature_data = f'{run.run_id}:{user.username}:{run.reproducibility_seed}:{now.isoformat()}'
    signature = f"SHA256-{hashlib.sha256(signature_data.encode()).hexdigest()[:24].upper()}"

    approval, _ = AllocationApproval.objects.update_or_create(
        run=run,
        defaults={
            'approved_by': actor,
            'approver_role': role.strip(),
            'approval_notes': notes.strip(),
            'approved_at': now,
            'is_published': True,
            'published_at': now,
            'digital_signature': signature,
        },
    )

    existing_letters = {
        letter.student_id: letter for letter in run.letters.order_by('generated_at', 'pk')
    }
    letters_to_create = []
    letters_to_update = []
    allocated_app_ids = []
    placed_students = set()
    occupied_beds = []
    for record in records:
        application = assigned_apps.get(record.student_id)
        if run.cycle_id and application is None:
            continue
        details = assignment_details(record)
        if details is None:
            continue
        if record.bed_id:
            bed = locked_beds[record.bed_id]
            available = bed.status in ('available', 'accessible') and bed.assigned_student_id is None
            already_assigned = bed.status == 'occupied' and bed.assigned_student_id == record.student_id
            if not (available or already_assigned):
                raise ValidationError(f'Bed {record.assigned_bed_label} is no longer available. Review the draft before publishing.')
            bed.status = 'occupied'
            bed.assigned_student_id = record.student_id
            occupied_beds.append(bed)
        existing_letter = existing_letters.get(record.student_id)
        values = letter_values(record, application, details, now, move_in_date)
        if existing_letter:
            values.pop('letter_id')
            for field, value in values.items():
                setattr(existing_letter, field, value)
            letters_to_update.append(existing_letter)
        else:
            letters_to_create.append(AllocationLetter(run=run, student_id=record.student_id, **values))
        if application:
            allocated_app_ids.append(application.pk)
        placed_students.add(record.student_id)

    AllocationLetter.objects.bulk_create(letters_to_create)
    AllocationLetter.objects.bulk_update(letters_to_update, [
        'hostel_name', 'room_number', 'bed_letter', 'room_type', 'fee_category',
        'academic_year', 'move_in_date', 'generated_at',
    ])
    applications.filter(pk__in=allocated_app_ids).update(status='allocated')
    Bed.objects.bulk_update(occupied_beds, ['status', 'assigned_student'])
    from housing.signals import sync_hostel_bed_metrics
    for hostel_id in {record.bed.room.hostel_id for record in records if record.bed_id}:
        sync_hostel_bed_metrics(hostel_id)

    waitlisted_students = run.parameters.get('waitlisted_student_ids')
    if waitlisted_students is None:
        waitlisted_students = WaitlistEntry.objects.filter(
            cycle_id=run.cycle_id, notes__endswith=f' in run {run.run_id}.',
            status__in=['active', 'offered'],
        ).values('student_id')
    applications.filter(student_id__in=waitlisted_students).exclude(
        student_id__in=placed_students,
    ).exclude(status__in=['in_progress', 'allocated']).update(status='waitlisted')

    run.status = 'published'
    run.save(update_fields=['status'])
    AuditLog.objects.create(
        action=f'Formally approved & published allocation run {run.run_id} (Signature: {signature})',
        actor=actor,
        entity_type='AllocationRun',
        entity_id=run.run_id,
        after_state={'status': 'published', 'approval_id': approval.pk},
    )
    return approval
