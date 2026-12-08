import json
import random
import string
from celery.result import EagerResult
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from kombu.exceptions import OperationalError

from housing.models import (
    AllocationCycle, AllocationRecord,
    AllocationRun, Application, AuditLog, Bed, Block, Hostel,
    Room, WaitlistEntry,
)
from housing.decorators import _get_user_role
from housing.tasks import dispatch_allocation_run
from housing.services.notifications import notify_event
from housing.services.publication import publish_allocation
from housing.services.waitlist import waitlist_for_hostel
from housing.services.overrides import override_draft_assignment
from housing.views import invalidate_allocation_caches


INVENTORY_WRITERS = ('hostel_admin', 'chief_warden', 'sys_admin', 'admin')
RUN_CREATORS = ('chief_warden', 'sys_admin', 'admin')
RUN_REVIEWERS = ('warden', *RUN_CREATORS)


def _api_auth_check(request, roles=None, *, require_write=False):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    if request.user.is_superuser:
        return None
    role = _get_user_role(request.user)
    if role not in ('dean', 'hostel_admin', *RUN_REVIEWERS):
        return JsonResponse({'error': 'Administrator privileges required'}, status=403)
    if role == 'dean' and require_write:
        return JsonResponse({'error': 'Dean of Student Welfare has read-only access'}, status=403)
    if roles is not None and role not in roles:
        return JsonResponse({'error': 'This role cannot access the requested resource.'}, status=403)
    return None


def _json_body(request):
    if not request.body:
        return {}
    try:
        return json.loads(request.body.decode('utf-8'))
    except Exception:
        return {}


# =============================================================================
# /api/v1/inventory/*
# =============================================================================

@require_http_methods(['GET', 'POST'])
def api_inventory_hostels(request):
    err = _api_auth_check(request, INVENTORY_WRITERS if request.method == 'POST' else None, require_write=request.method == 'POST')
    if err:
        return err

    if request.method == 'GET':
        data = list(Hostel.objects.values(
            'id', 'name', 'slug', 'location', 'gender_policy',
            'price_per_semester', 'total_beds', 'beds_available', 'is_active'
        ))
        return JsonResponse({'count': len(data), 'hostels': data})

    body = _json_body(request)
    name = (body.get('name') or '').strip()
    slug = (body.get('slug') or '').strip()
    if not name or not slug:
        return JsonResponse({'error': 'name and slug are required'}, status=400)
    h = Hostel.objects.create(
        name=name,
        slug=slug,
        location=body.get('location', 'Main Campus'),
        gender_policy=body.get('gender_policy', 'coed'),
        price_per_semester=int(body.get('price_per_semester', 18000)),
        total_beds=int(body.get('total_beds', 60)),
        beds_available=int(body.get('beds_available', 60)),
        image_url=body.get('image_url', 'https://example.com/hostel.jpg'),
        is_active=bool(body.get('is_active', True)),
    )
    return JsonResponse({'id': h.id, 'name': h.name, 'slug': h.slug}, status=201)


@require_http_methods(['GET', 'POST'])
def api_inventory_blocks(request):
    err = _api_auth_check(request, INVENTORY_WRITERS if request.method == 'POST' else None, require_write=request.method == 'POST')
    if err:
        return err

    if request.method == 'GET':
        data = list(Block.objects.values(
            'id', 'hostel_id', 'hostel__name', 'name', 'code', 'gender_policy', 'floors_count', 'is_active'
        ))
        return JsonResponse({'count': len(data), 'blocks': data})

    body = _json_body(request)
    hostel = get_object_or_404(Hostel, pk=body.get('hostel_id'))
    b = Block.objects.create(
        hostel=hostel,
        name=(body.get('name') or '').strip() or 'Block A',
        code=(body.get('code') or '').strip().upper(),
        gender_policy=body.get('gender_policy', 'coed'),
        floors_count=int(body.get('floors_count', 3)),
    )
    return JsonResponse({'id': b.id, 'code': b.code, 'hostel_id': hostel.id}, status=201)


@require_http_methods(['GET', 'POST'])
def api_inventory_rooms(request):
    err = _api_auth_check(request, INVENTORY_WRITERS if request.method == 'POST' else None, require_write=request.method == 'POST')
    if err:
        return err

    if request.method == 'GET':
        data = list(Room.objects.values(
            'id', 'hostel_id', 'block_id', 'room_number', 'floor_number',
            'room_type', 'capacity', 'is_accessible', 'fee_category', 'status'
        ))
        return JsonResponse({'count': len(data), 'rooms': data})

    body = _json_body(request)
    hostel = get_object_or_404(Hostel, pk=body.get('hostel_id'))
    block = Block.objects.filter(pk=body.get('block_id')).first() if body.get('block_id') else None
    r = Room.objects.create(
        hostel=hostel,
        block=block,
        room_number=body.get('room_number', '').strip(),
        floor_number=int(body.get('floor_number', 1)),
        floor=f"Floor {int(body.get('floor_number', 1))}",
        room_type=body.get('room_type', 'Twin'),
        capacity=int(body.get('capacity', 2)),
        is_accessible=bool(body.get('is_accessible', False)),
        fee_category=body.get('fee_category', 'Standard'),
        status=body.get('status', 'active'),
    )
    return JsonResponse({'id': r.id, 'room_number': r.room_number}, status=201)


@require_http_methods(['GET', 'POST'])
def api_inventory_beds(request):
    err = _api_auth_check(request, INVENTORY_WRITERS if request.method == 'POST' else None, require_write=request.method == 'POST')
    if err:
        return err

    if request.method == 'GET':
        data = list(Bed.objects.values(
            'id', 'room_id', 'room__room_number', 'bed_letter', 'status', 'is_accessible'
        ))
        return JsonResponse({'count': len(data), 'beds': data})

    body = _json_body(request)
    room = get_object_or_404(Room, pk=body.get('room_id'))
    bed = Bed.objects.create(
        room=room,
        bed_letter=(body.get('bed_letter') or 'A').strip().upper(),
        status=body.get('status', 'available'),
        is_accessible=bool(body.get('is_accessible', False)),
        notes=body.get('notes', ''),
    )
    return JsonResponse({'id': bed.id, 'bed_letter': bed.bed_letter, 'status': bed.status}, status=201)


@require_http_methods(['GET'])
def api_inventory_occupancy(request):
    """P04 Integration Endpoint: live occupancy breakdown by hostel and room type."""
    err = _api_auth_check(request)
    if err:
        return err

    hostel_stats = []
    for h in Hostel.objects.filter(is_active=True).order_by('name'):
        agg = Bed.objects.filter(room__hostel=h).aggregate(
            total=Count('id'),
            occupied=Count('id', filter=Q(status='occupied')),
            available=Count('id', filter=Q(status='available')),
            reserved=Count('id', filter=Q(status='reserved')),
            accessible=Count('id', filter=Q(is_accessible=True)),
        )
        total = agg['total'] or 0
        occ = agg['occupied'] or 0
        hostel_stats.append({
            'hostel_id': h.id,
            'hostel_name': h.name,
            'slug': h.slug,
            'total_beds': total,
            'occupied_beds': occ,
            'available_beds': agg['available'] or 0,
            'reserved_beds': agg['reserved'] or 0,
            'accessible_beds': agg['accessible'] or 0,
            'occupancy_rate': round((occ / total) * 100.0, 1) if total else 0.0,
        })
    return JsonResponse({'generated_at': timezone.now().isoformat(), 'hostels': hostel_stats})


# =============================================================================
# /api/v1/cycles/<cycle_id>/applications & /allocate
# =============================================================================

@require_http_methods(['GET'])
def api_cycle_applications(request, cycle_id):
    err = _api_auth_check(request, INVENTORY_WRITERS, require_write=request.method == 'POST')
    if err:
        return err

    cycle = get_object_or_404(AllocationCycle, cycle_id=cycle_id)
    apps = list(
        Application.objects.filter(cycle=cycle)
        .select_related('student')
        .values(
            'id', 'application_id', 'student__student_id', 'student__name',
            'quota', 'fee_category', 'accessibility_required',
            'document_verified', 'document_status', 'status', 'eligibility_reasons'
        )
    )
    return JsonResponse({'cycle_id': cycle.cycle_id, 'count': len(apps), 'applications': apps})


@require_http_methods(['POST'])
def api_cycle_allocate(request, cycle_id):
    err = _api_auth_check(request, RUN_CREATORS, require_write=request.method == 'POST')
    if err:
        return err

    cycle = get_object_or_404(AllocationCycle, cycle_id=cycle_id)
    body = _json_body(request)
    seed = (body.get('seed') or '').strip() or f"NST-{''.join(random.choices(string.hexdigits.upper()[:16], k=6))}"
    title = (body.get('title') or '').strip() or f"{cycle.title} Draft"
    run_id = f"AR-{cycle.cycle_id}-{''.join(random.choices(string.digits, k=4))}"

    run = AllocationRun.objects.create(
        run_id=run_id,
        cycle=cycle,
        title=title,
        status='draft',
        validation_status='Running',
        reproducibility_seed=seed,
        parameters=body.get('parameters', {}),
    )
    try:
        result = dispatch_allocation_run(run, request.user.get_full_name() or request.user.username)
    except OperationalError:
        return JsonResponse({'error': 'Allocation queue unavailable.', 'run_id': run.run_id}, status=503)
    invalidate_allocation_caches()
    if isinstance(result, EagerResult):
        return JsonResponse({'success': True, **result.get()}, status=201)
    return JsonResponse({'success': True, 'run_id': run.run_id, 'status': 'queued'}, status=202)


# =============================================================================
# /api/v1/drafts/<run_id>, /override, /publish
# =============================================================================

@require_http_methods(['GET'])
def api_draft_detail(request, run_id):
    err = _api_auth_check(request, RUN_REVIEWERS, require_write=request.method == 'POST')
    if err:
        return err

    run = get_object_or_404(AllocationRun, run_id=run_id)
    assignments = AllocationRecord.objects.filter(run=run)
    if not request.user.is_superuser and _get_user_role(request.user) == 'warden':
        assignments = assignments.filter(bed__room__hostel_id=request.user.profile.assigned_hostel_id)
    records = list(
        assignments
        .select_related('student', 'bed')
        .values(
            'id', 'student__student_id', 'student__name', 'bed_id',
            'assigned_bed_label', 'preference_matched', 'status',
            'assignment_explanation', 'is_overridden', 'override_reason'
        )
    )
    return JsonResponse({
        'run_id': run.run_id,
        'title': run.title,
        'status': run.status,
        'seed': run.reproducibility_seed,
        'progress_percent': run.progress_percent,
        'allocated_count': run.allocated_count,
        'waitlisted_count': run.waitlisted_count,
        'top_preference_percent': float(run.top_preference_percent),
        'assignments': records,
    })


@require_http_methods(['POST'])
def api_draft_override_v1(request, run_id):
    err = _api_auth_check(request, RUN_REVIEWERS, require_write=request.method == 'POST')
    if err:
        return err

    run = get_object_or_404(AllocationRun, run_id=run_id)
    if run.status == 'published':
        return JsonResponse({'error': 'Published allocation runs are immutable and cannot be overridden.'}, status=400)

    body = _json_body(request)
    if not isinstance(body, dict):
        return JsonResponse({'error': 'Expected a JSON object.'}, status=400)
    record = get_object_or_404(AllocationRecord, pk=body.get('assignment_id'), run=run)
    new_bed = get_object_or_404(Bed, pk=body.get('new_bed_id'))
    try:
        rec, ov = override_draft_assignment(record, new_bed, user=request.user, reason=body.get('reason'))
    except PermissionDenied as error:
        return JsonResponse({'error': str(error)}, status=403)
    except ValidationError as error:
        return JsonResponse({'error': error.messages[0]}, status=400)
    invalidate_allocation_caches()
    return JsonResponse({'success': True, 'override_id': ov.id, 'assigned_bed_label': rec.assigned_bed_label})


@require_http_methods(['POST'])
def api_draft_publish_v1(request, run_id):
    err = _api_auth_check(request, RUN_REVIEWERS, require_write=request.method == 'POST')
    if err:
        return err

    run = get_object_or_404(AllocationRun, run_id=run_id)
    body = _json_body(request)
    if not isinstance(body, dict):
        return JsonResponse({'error': 'Expected a JSON object.'}, status=400)
    try:
        approval = publish_allocation(
            run, user=request.user, notes=body.get('approval_notes', ''),
            role=body.get('approver_role', 'Warden'),
            move_in_date=body.get('move_in_date', ''),
        )
    except ValidationError as error:
        return JsonResponse({'error': error.messages[0]}, status=400)
    except PermissionDenied as error:
        return JsonResponse({'error': str(error)}, status=403)

    notify_event(
        event_type='final_allocation',
        title=f"Allocation Published: {run.run_id}",
        message=f"Run {run.run_id} has been approved by {approval.approved_by} and published.",
        send_sms=True,
    )
    invalidate_allocation_caches()
    return JsonResponse({'success': True, 'run_id': run.run_id, 'status': 'published', 'digital_signature': approval.digital_signature})


# =============================================================================
# /api/v1/waitlist/
# =============================================================================

@require_http_methods(['GET'])
def api_waitlist_list(request):
    err = _api_auth_check(request, RUN_REVIEWERS, require_write=request.method == 'POST')
    if err:
        return err

    waitlist = WaitlistEntry.objects.all()
    if not request.user.is_superuser and _get_user_role(request.user) == 'warden':
        waitlist = waitlist_for_hostel(waitlist, request.user.profile.assigned_hostel)
    entries = list(
        waitlist.select_related('student', 'cycle')
        .order_by('tier', 'position')
        .values(
            'id', 'position', 'tier', 'tier_label', 'priority_points',
            'student__student_id', 'student__name', 'preferred_hostels',
            'room_type_preference', 'status', 'offer_bed_label', 'offer_expires_at'
        )
    )
    return JsonResponse({'count': len(entries), 'waitlist': entries})
