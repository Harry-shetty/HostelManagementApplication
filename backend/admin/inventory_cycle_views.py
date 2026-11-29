import csv
import io
import json
from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.db import transaction
from django.utils.dateparse import parse_datetime
from django.utils.text import slugify
from django.utils import timezone

from housing.models import (
    Hostel, Block, Room, Bed, AllocationCycle, EligibilityRule,
    Application, AuditLog
)
from housing.decorators import hostel_admin_required, admin_required
from housing.views import get_base_context, invalidate_allocation_caches, invalidate_student_caches
from housing.services.eligibility import evaluate_application_eligibility


def _parse_bool(val, default=False):
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    return str(val).strip().lower() in ('1', 'true', 'yes', 'on', 'y')


def _parse_json_field(raw, default):
    if not raw or not str(raw).strip():
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


# =============================================================================
# M1: INVENTORY CRUD & CSV BULK IMPORT
# =============================================================================

@hostel_admin_required
def inventory_manage_view(request):
    ctx = get_base_context(request, 'inventory-manage', is_admin=True)
    ctx.update({
        'hostels': Hostel.objects.all().order_by('name'),
        'blocks': Block.objects.select_related('hostel', 'warden').order_by('hostel__name', 'code'),
        'rooms': Room.objects.select_related('hostel', 'block').order_by('hostel__name', 'room_number')[:120],
        'beds': Bed.objects.select_related('room__hostel', 'assigned_student').order_by('room__room_number', 'bed_letter')[:160],
        'import_errors': request.session.pop('bulk_import_errors', []),
    })
    return render(request, 'admin_panel/inventory_manage.html', ctx)


@hostel_admin_required
@require_POST
def inventory_hostel_save(request):
    hostel_id = request.POST.get('hostel_id')
    action = request.POST.get('action', 'save')
    actor = request.user.get_full_name() or request.user.username

    if action == 'deactivate' and hostel_id:
        hostel = get_object_or_404(Hostel, pk=hostel_id)
        hostel.is_active = not hostel.is_active
        hostel.save(update_fields=['is_active'])
        AuditLog.objects.create(
            action=f"{'Activated' if hostel.is_active else 'Deactivated'} hostel {hostel.name}",
            actor=actor,
            entity_type='Hostel',
            entity_id=str(hostel.id),
            after_state={'is_active': hostel.is_active},
        )
        invalidate_allocation_caches()
        messages.success(request, f"Hostel '{hostel.name}' {'activated' if hostel.is_active else 'deactivated'}.")
        return redirect('inventory-manage')

    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, "Hostel name is required.")
        return redirect('inventory-manage')

    slug = request.POST.get('slug', '').strip() or slugify(name)
    location = request.POST.get('location', '').strip() or 'Main Campus'
    gender_policy = request.POST.get('gender_policy', 'coed')
    price = int(request.POST.get('price_per_semester') or 18000)
    total_beds = int(request.POST.get('total_beds') or 60)
    image_url = request.POST.get('image_url', '').strip() or 'https://images.unsplash.com/photo-1555854877-bab0e564b8d5?auto=format&fit=crop&w=1200&q=85'
    is_active = _parse_bool(request.POST.get('is_active', 'on'), default=True)

    if hostel_id:
        hostel = get_object_or_404(Hostel, pk=hostel_id)
        hostel.name = name
        hostel.slug = slug
        hostel.location = location
        hostel.gender_policy = gender_policy
        hostel.price_per_semester = price
        hostel.total_beds = total_beds
        hostel.image_url = image_url
        hostel.is_active = is_active
        hostel.save()
        msg = f"Updated hostel '{hostel.name}'."
    else:
        hostel = Hostel.objects.create(
            name=name, slug=slug, location=location, gender_policy=gender_policy,
            price_per_semester=price, total_beds=total_beds, beds_available=total_beds,
            image_url=image_url, is_active=is_active,
        )
        msg = f"Created hostel '{hostel.name}'."

    AuditLog.objects.create(action=msg, actor=actor, entity_type='Hostel', entity_id=str(hostel.id))
    invalidate_allocation_caches()
    messages.success(request, msg)
    return redirect('inventory-manage')


@hostel_admin_required
@require_POST
def inventory_block_save(request):
    block_id = request.POST.get('block_id')
    action = request.POST.get('action', 'save')
    actor = request.user.get_full_name() or request.user.username

    if action == 'deactivate' and block_id:
        block = get_object_or_404(Block, pk=block_id)
        block.is_active = not block.is_active
        block.save(update_fields=['is_active'])
        AuditLog.objects.create(
            action=f"{'Activated' if block.is_active else 'Deactivated'} block {block.code}",
            actor=actor, entity_type='Block', entity_id=str(block.id),
        )
        invalidate_allocation_caches()
        messages.success(request, f"Block '{block.code}' updated.")
        return redirect('inventory-manage')

    hostel = get_object_or_404(Hostel, pk=request.POST.get('hostel_id'))
    name = request.POST.get('name', '').strip()
    code = request.POST.get('code', '').strip().upper()
    gender_policy = request.POST.get('gender_policy', 'coed')
    floors_count = int(request.POST.get('floors_count') or 3)

    if not name or not code:
        messages.error(request, "Block name and code are required.")
        return redirect('inventory-manage')

    if block_id:
        block = get_object_or_404(Block, pk=block_id)
        block.hostel = hostel
        block.name = name
        block.code = code
        block.gender_policy = gender_policy
        block.floors_count = floors_count
        block.save()
        msg = f"Updated block {block.code}."
    else:
        block = Block.objects.create(
            hostel=hostel, name=name, code=code,
            gender_policy=gender_policy, floors_count=floors_count,
        )
        msg = f"Created block {block.code} in {hostel.name}."

    AuditLog.objects.create(action=msg, actor=actor, entity_type='Block', entity_id=str(block.id))
    invalidate_allocation_caches()
    messages.success(request, msg)
    return redirect('inventory-manage')


@hostel_admin_required
@require_POST
def inventory_room_save(request):
    room_id = request.POST.get('room_id')
    action = request.POST.get('action', 'save')
    actor = request.user.get_full_name() or request.user.username

    if action == 'deactivate' and room_id:
        room = get_object_or_404(Room, pk=room_id)
        room.status = 'maintenance' if room.status == 'active' else 'active'
        room.save(update_fields=['status'])
        AuditLog.objects.create(
            action=f"Set room {room.room_number} status to {room.status}",
            actor=actor, entity_type='Room', entity_id=str(room.id),
        )
        invalidate_allocation_caches()
        messages.success(request, f"Room {room.room_number} marked as {room.status}.")
        return redirect('inventory-manage')

    hostel = get_object_or_404(Hostel, pk=request.POST.get('hostel_id'))
    block_id = request.POST.get('block_id')
    block = Block.objects.filter(pk=block_id).first() if block_id else None
    room_number = request.POST.get('room_number', '').strip()
    floor_number = int(request.POST.get('floor_number') or 1)
    room_type = request.POST.get('room_type', 'Twin')
    capacity = int(request.POST.get('capacity') or (1 if room_type == 'Single' else 2))
    is_accessible = _parse_bool(request.POST.get('is_accessible'))
    fee_category = request.POST.get('fee_category', 'Standard').strip() or 'Standard'
    status = request.POST.get('status', 'active')

    if not room_number:
        messages.error(request, "Room number is required.")
        return redirect('inventory-manage')

    if room_id:
        room = get_object_or_404(Room, pk=room_id)
        room.hostel = hostel
        room.block = block
        room.room_number = room_number
        room.floor_number = floor_number
        room.floor = f"Floor {floor_number}"
        room.room_type = room_type
        room.capacity = capacity
        room.is_accessible = is_accessible
        room.access_type = 'Accessible' if is_accessible else 'Standard'
        room.fee_category = fee_category
        room.status = status
        room.save()
        msg = f"Updated room {room.room_number}."
    else:
        room = Room.objects.create(
            hostel=hostel, block=block, room_number=room_number,
            floor_number=floor_number, floor=f"Floor {floor_number}",
            wing=block.name if block else 'Main Wing',
            room_type=room_type, capacity=capacity, is_accessible=is_accessible,
            access_type='Accessible' if is_accessible else 'Standard',
            fee_category=fee_category, status=status,
        )
        msg = f"Created room {room.room_number} in {hostel.name}."

    AuditLog.objects.create(action=msg, actor=actor, entity_type='Room', entity_id=str(room.id))
    invalidate_allocation_caches()
    messages.success(request, msg)
    return redirect('inventory-manage')


@hostel_admin_required
@require_POST
def inventory_bed_save(request):
    bed_id = request.POST.get('bed_id')
    action = request.POST.get('action', 'save')
    actor = request.user.get_full_name() or request.user.username

    if action == 'deactivate' and bed_id:
        bed = get_object_or_404(Bed, pk=bed_id)
        bed.status = 'maintenance' if bed.status != 'maintenance' else 'available'
        bed.save(update_fields=['status'])
        AuditLog.objects.create(
            action=f"Set bed {bed.room.room_number}{bed.bed_letter} status to {bed.status}",
            actor=actor, entity_type='Bed', entity_id=str(bed.id),
        )
        invalidate_allocation_caches()
        messages.success(request, f"Bed {bed.room.room_number}{bed.bed_letter} marked as {bed.status}.")
        return redirect('inventory-manage')

    room = get_object_or_404(Room, pk=request.POST.get('room_id'))
    bed_letter = request.POST.get('bed_letter', '').strip().upper()
    is_accessible = _parse_bool(request.POST.get('is_accessible'))
    status = request.POST.get('status', 'available')
    notes = request.POST.get('notes', '').strip()

    if not bed_letter:
        messages.error(request, "Bed letter is required.")
        return redirect('inventory-manage')

    if bed_id:
        bed = get_object_or_404(Bed, pk=bed_id)
        bed.room = room
        bed.bed_letter = bed_letter
        bed.is_accessible = is_accessible
        bed.status = status
        bed.notes = notes
        bed.save()
        msg = f"Updated bed {room.room_number}{bed.bed_letter}."
    else:
        bed = Bed.objects.create(
            room=room, bed_letter=bed_letter, is_accessible=is_accessible,
            status=status, notes=notes,
        )
        msg = f"Created bed {room.room_number}{bed.bed_letter}."

    AuditLog.objects.create(action=msg, actor=actor, entity_type='Bed', entity_id=str(bed.id))
    invalidate_allocation_caches()
    messages.success(request, msg)
    return redirect('inventory-manage')


@hostel_admin_required
@require_POST
def inventory_bulk_import(request):
    """
    CSV Bulk Import for Rooms and Beds using bulk_create() inside transaction.atomic().
    Expected CSV headers:
      hostel_slug,block_code,room_number,floor_number,room_type,capacity,is_accessible,fee_category,bed_letters
    Returns JSON if Accept: application/json or X-Requested-With, else redirects with row-level errors.
    """
    wants_json = (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('Accept', '')
    )

    csv_file = request.FILES.get('csv_file')
    if not csv_file:
        if wants_json:
            return JsonResponse({'success': False, 'errors': ['No CSV file uploaded.']}, status=400)
        messages.error(request, "Please upload a CSV file.")
        return redirect('inventory-manage')

    try:
        decoded = csv_file.read().decode('utf-8-sig')
    except Exception:
        if wants_json:
            return JsonResponse({'success': False, 'errors': ['File must be UTF-8 encoded CSV.']}, status=400)
        messages.error(request, "CSV file must be UTF-8 encoded.")
        return redirect('inventory-manage')

    reader = csv.DictReader(io.StringIO(decoded))
    required_cols = {'hostel_slug', 'room_number', 'floor_number', 'room_type'}
    headers = set(reader.fieldnames or [])
    missing_cols = required_cols - headers
    if missing_cols:
        err = f"Missing required CSV columns: {', '.join(sorted(missing_cols))}"
        if wants_json:
            return JsonResponse({'success': False, 'errors': [err]}, status=400)
        messages.error(request, err)
        return redirect('inventory-manage')

    hostels_by_slug = {h.slug: h for h in Hostel.objects.all()}
    blocks_by_key = {(b.hostel_id, b.code.upper()): b for b in Block.objects.all()}
    valid_room_types = {'Single', 'Twin', 'Triple'}

    row_errors = []
    parsed_rows = []
    seen_room_keys = set()

    for line_num, row in enumerate(reader, start=2):
        h_slug = (row.get('hostel_slug') or '').strip()
        b_code = (row.get('block_code') or '').strip().upper()
        room_num = (row.get('room_number') or '').strip()
        floor_raw = (row.get('floor_number') or '').strip()
        r_type = (row.get('room_type') or '').strip()
        cap_raw = (row.get('capacity') or '').strip()
        acc_raw = (row.get('is_accessible') or 'false').strip()
        fee_cat = (row.get('fee_category') or 'Standard').strip() or 'Standard'
        beds_raw = (row.get('bed_letters') or '').strip()

        hostel = hostels_by_slug.get(h_slug)
        if not hostel:
            row_errors.append(f"Row {line_num}: Unknown hostel_slug '{h_slug}'.")
            continue

        block = None
        if b_code:
            block = blocks_by_key.get((hostel.id, b_code))
            if not block:
                row_errors.append(f"Row {line_num}: Unknown block_code '{b_code}' for hostel '{h_slug}'.")
                continue

        if not room_num:
            row_errors.append(f"Row {line_num}: room_number is required.")
            continue

        if (hostel.id, room_num) in seen_room_keys:
            row_errors.append(f"Row {line_num}: Duplicate room_number '{room_num}' in CSV.")
            continue
        seen_room_keys.add((hostel.id, room_num))

        try:
            floor_num = int(floor_raw)
            if floor_num < 0:
                raise ValueError()
        except ValueError:
            row_errors.append(f"Row {line_num}: Invalid floor_number '{floor_raw}'.")
            continue

        if r_type not in valid_room_types:
            row_errors.append(f"Row {line_num}: Invalid room_type '{r_type}' (must be Single, Twin, or Triple).")
            continue

        default_cap = {'Single': 1, 'Twin': 2, 'Triple': 3}[r_type]
        try:
            capacity = int(cap_raw) if cap_raw else default_cap
            if capacity < 1:
                raise ValueError()
        except ValueError:
            row_errors.append(f"Row {line_num}: Invalid capacity '{cap_raw}'.")
            continue

        is_accessible = _parse_bool(acc_raw)
        if beds_raw:
            bed_letters = [b.strip().upper() for b in beds_raw.replace(';', ',').split(',') if b.strip()]
        else:
            bed_letters = ['A', 'B', 'C'][:capacity]

        parsed_rows.append({
            'hostel': hostel,
            'block': block,
            'room_number': room_num,
            'floor_number': floor_num,
            'room_type': r_type,
            'capacity': capacity,
            'is_accessible': is_accessible,
            'fee_category': fee_cat,
            'bed_letters': bed_letters,
        })

    if row_errors:
        if wants_json:
            return JsonResponse({'success': False, 'errors': row_errors, 'created_rooms': 0, 'created_beds': 0}, status=400)
        request.session['bulk_import_errors'] = row_errors
        messages.error(request, f"Bulk import aborted with {len(row_errors)} validation error(s). No records were created.")
        return redirect('inventory-manage')

    if not parsed_rows:
        if wants_json:
            return JsonResponse({'success': False, 'errors': ['CSV file contained no data rows.']}, status=400)
        messages.warning(request, "CSV file contained no data rows.")
        return redirect('inventory-manage')

    with transaction.atomic():
        rooms_to_create = [
            Room(
                hostel=item['hostel'],
                block=item['block'],
                room_number=item['room_number'],
                floor=f"Floor {item['floor_number']}",
                floor_number=item['floor_number'],
                wing=item['block'].name if item['block'] else 'Main Wing',
                room_type=item['room_type'],
                capacity=item['capacity'],
                is_accessible=item['is_accessible'],
                access_type='Accessible' if item['is_accessible'] else 'Standard',
                fee_category=item['fee_category'],
                status='active',
            )
            for item in parsed_rows
        ]
        created_rooms = Room.objects.bulk_create(rooms_to_create)

        beds_to_create = []
        for room_obj, item in zip(created_rooms, parsed_rows):
            for letter in item['bed_letters']:
                beds_to_create.append(
                    Bed(
                        room=room_obj,
                        bed_letter=letter,
                        status='available',
                        is_accessible=item['is_accessible'],
                    )
                )
        created_beds = Bed.objects.bulk_create(beds_to_create)

        actor = request.user.get_full_name() or request.user.username
        AuditLog.objects.create(
            action=f"CSV bulk import created {len(created_rooms)} rooms and {len(created_beds)} beds",
            actor=actor,
            entity_type='InventoryImport',
            after_state={'rooms_created': len(created_rooms), 'beds_created': len(created_beds)},
        )

    invalidate_allocation_caches()
    if wants_json:
        return JsonResponse({
            'success': True,
            'created_rooms': len(created_rooms),
            'created_beds': len(created_beds),
            'errors': [],
        })
    messages.success(request, f"Successfully imported {len(created_rooms)} rooms and {len(created_beds)} beds.")
    return redirect('inventory-manage')


# =============================================================================
# M2: CYCLE CONFIGURATION & M3: ELIGIBILITY RULE MANAGEMENT
# =============================================================================

@hostel_admin_required
def cycles_config_view(request):
    if request.method == 'POST':
        form_kind = request.POST.get('form_kind', 'cycle')
        actor = request.user.get_full_name() or request.user.username

        if form_kind == 'rule':
            rule_id = request.POST.get('rule_id')
            code = request.POST.get('code', '').strip().upper()
            name = request.POST.get('name', '').strip()
            rule_type = request.POST.get('rule_type', 'custom')
            category = request.POST.get('category', 'General Policy').strip()
            description = request.POST.get('description', '').strip()
            failure_message = request.POST.get('failure_message', '').strip()
            condition_json = _parse_json_field(request.POST.get('condition_json'), {})
            is_mandatory = _parse_bool(request.POST.get('is_mandatory', 'on'), default=True)
            is_active = _parse_bool(request.POST.get('is_active', 'on'), default=True)

            if not code or not name:
                messages.error(request, "Rule code and name are required.")
                return redirect('admin-cycles')

            if rule_id:
                rule = get_object_or_404(EligibilityRule, pk=rule_id)
                rule.code = code
                rule.name = name
                rule.rule_type = rule_type
                rule.category = category
                rule.description = description
                rule.failure_message = failure_message
                rule.condition_json = condition_json
                rule.is_mandatory = is_mandatory
                rule.is_active = is_active
                rule.save()
                msg = f"Updated eligibility rule {rule.code}."
            else:
                rule = EligibilityRule.objects.create(
                    code=code, name=name, rule_type=rule_type, category=category,
                    description=description or name, failure_message=failure_message,
                    condition_json=condition_json, is_mandatory=is_mandatory, is_active=is_active,
                )
                msg = f"Created eligibility rule {rule.code}."

            AuditLog.objects.create(action=msg, actor=actor, entity_type='EligibilityRule', entity_id=str(rule.id))
            messages.success(request, msg)
            return redirect('admin-cycles')

        # Cycle create/edit
        pk = request.POST.get('cycle_pk')
        cycle_id = request.POST.get('cycle_id', '').strip().upper()
        title = request.POST.get('title', '').strip()
        academic_year = request.POST.get('academic_year', '2025/26').strip()
        status = request.POST.get('status', 'open')
        is_active = _parse_bool(request.POST.get('is_active'))
        description = request.POST.get('description', '').strip()

        w_open = parse_datetime(request.POST.get('window_open', ''))
        w_close = parse_datetime(request.POST.get('window_close', ''))
        if not w_open or not w_close:
            messages.error(request, "Valid window_open and window_close timestamps are required.")
            return redirect('admin-cycles')
        if timezone.is_naive(w_open):
            w_open = timezone.make_aware(w_open)
        if timezone.is_naive(w_close):
            w_close = timezone.make_aware(w_close)
        if w_close <= w_open:
            messages.error(request, "window_close must be after window_open.")
            return redirect('admin-cycles')

        quota_dist = _parse_json_field(request.POST.get('quota_distribution'), {})
        priority_weights = _parse_json_field(request.POST.get('priority_weights'), {'preference': 0.65, 'compatibility': 0.35})
        raw_docs = request.POST.get('document_requirements', '').strip()
        if raw_docs.startswith('['):
            doc_reqs = _parse_json_field(raw_docs, [])
        else:
            doc_reqs = [d.strip() for d in raw_docs.split(',') if d.strip()]

        with transaction.atomic():
            if is_active:
                AllocationCycle.objects.exclude(pk=pk or 0).update(is_active=False)

            if pk:
                cycle = get_object_or_404(AllocationCycle, pk=pk)
                cycle.cycle_id = cycle_id or cycle.cycle_id
                cycle.title = title or cycle.title
                cycle.academic_year = academic_year
                cycle.window_open = w_open
                cycle.window_close = w_close
                cycle.status = status
                cycle.is_active = is_active
                cycle.description = description
                cycle.quota_distribution = quota_dist
                cycle.priority_weights = priority_weights
                cycle.document_requirements = doc_reqs
                cycle.save()
                msg = f"Updated allocation cycle {cycle.cycle_id}."
            else:
                cycle = AllocationCycle.objects.create(
                    cycle_id=cycle_id, title=title, academic_year=academic_year,
                    window_open=w_open, window_close=w_close, status=status,
                    is_active=is_active, description=description,
                    quota_distribution=quota_dist, priority_weights=priority_weights,
                    document_requirements=doc_reqs,
                )
                msg = f"Created allocation cycle {cycle.cycle_id}."

            AuditLog.objects.create(action=msg, actor=actor, entity_type='AllocationCycle', entity_id=cycle.cycle_id)

        invalidate_allocation_caches()
        invalidate_student_caches()
        messages.success(request, msg)
        return redirect('admin-cycles')

    ctx = get_base_context(request, 'admin-cycles', is_admin=True)
    ctx.update({
        'cycles': AllocationCycle.objects.all().order_by('-is_active', '-created_at'),
        'rules': EligibilityRule.objects.all().order_by('code'),
        'rule_types': EligibilityRule.RULE_TYPE_CHOICES,
    })
    return render(request, 'admin_panel/cycles.html', ctx)


# =============================================================================
# M2: DOCUMENT VERIFICATION QUEUE
# =============================================================================

@admin_required
def document_queue_view(request):
    if request.method == 'POST':
        app_id = request.POST.get('application_id')
        decision = request.POST.get('decision')  # 'approve' or 'reject'
        reason = request.POST.get('reason', '').strip()

        app = get_object_or_404(Application, pk=app_id)
        if decision == 'reject' and not reason:
            messages.error(request, "A rejection reason is mandatory when rejecting a document.")
            return redirect('admin-documents')

        before = {
            'document_verified': app.document_verified,
            'document_status': app.document_status,
        }
        if decision == 'approve':
            app.document_verified = True
            app.document_status = 'approved'
            app.document_review_reason = reason or 'Verified by housing staff.'
        elif decision == 'reject':
            app.document_verified = False
            app.document_status = 'rejected'
            app.document_review_reason = reason
        else:
            messages.error(request, "Invalid document review decision.")
            return redirect('admin-documents')

        app.save(update_fields=['document_verified', 'document_status', 'document_review_reason'])
        is_eligible, reasons = evaluate_application_eligibility(app, persist=True)

        actor = request.user.get_full_name() or request.user.username
        AuditLog.objects.create(
            action=f"Document {app.document_status} for application {app.application_id} ({app.student.name})",
            actor=actor,
            entity_type='Application',
            entity_id=app.application_id,
            before_state=before,
            after_state={
                'document_verified': app.document_verified,
                'document_status': app.document_status,
                'reason': app.document_review_reason,
                'is_eligible': is_eligible,
            },
        )
        invalidate_student_caches()
        messages.success(
            request,
            f"Document for {app.student.name} ({app.application_id}) marked {app.document_status}."
        )
        return redirect('admin-documents')

    status_filter = request.GET.get('status', 'all')
    apps_qs = Application.objects.select_related('student', 'cycle').order_by('-submitted_at', '-created_at')
    if status_filter in ('pending', 'approved', 'rejected'):
        apps_qs = apps_qs.filter(document_status=status_filter)

    ctx = get_base_context(request, 'admin-documents', is_admin=True)
    ctx.update({
        'applications': apps_qs,
        'status_filter': status_filter,
        'pending_count': Application.objects.filter(document_status='pending').count(),
        'approved_count': Application.objects.filter(document_status='approved').count(),
        'rejected_count': Application.objects.filter(document_status='rejected').count(),
    })
    return render(request, 'admin_panel/document_queue.html', ctx)
