from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.contrib.auth import update_session_auth_hash
from django.contrib import messages
from django.utils import timezone
from django.urls import reverse
from django.db import transaction
from django.core.cache import cache
import json
import random
import string
import re

import hashlib

from housing.models import (
    Hostel, Block, Student, Room, Bed, AllocationCycle, AllocationRun,
    AllocationRecord, Override, AuditLog, UserProfile, AllocationApproval,
    AllocationLetter, Application
)
from housing.decorators import admin_required, dean_or_admin_required
from housing.views import get_base_context, invalidate_allocation_caches

def _compute_admin_overview_metrics(user):
    from datetime import timedelta
    from django.db.models import Count, Q
    from django.utils.timesince import timesince

    now = timezone.localtime(timezone.now())
    hour = now.hour
    if hour < 12:
        greeting = 'Good morning'
    elif hour < 17:
        greeting = 'Good afternoon'
    else:
        greeting = 'Good evening'

    display_name = user.get_full_name() or user.username
    date_label = now.strftime('%A, %d %B').upper()

    # Signal-invalidated 60s cache (cleared immediately on any DB write via housing/signals.py)
    snapshot = cache.get('admin_overview_live_snapshot')
    if snapshot is None:
        hostels_qs = list(
            Hostel.objects.filter(is_active=True)
            .order_by('name')
            .values('id', 'name', 'total_beds', 'beds_available', 'occupancy_percent')
        )

        # Single GROUP BY query replaces N+1 per-hostel Bed aggregates + global Bed aggregate
        bed_by_hostel = {
            row['room__hostel_id']: row
            for row in Bed.objects.values('room__hostel_id').annotate(
                total=Count('id'),
                occupied=Count('id', filter=Q(status='occupied')),
                available=Count('id', filter=Q(status='available')),
                accessible_avail=Count('id', filter=Q(status='available', is_accessible=True)),
                accessible_total=Count('id', filter=Q(is_accessible=True)),
                conflicts=Count('id', filter=Q(status__in=['reserved', 'maintenance'])),
            )
        }

        hostel_bars = []
        total_beds_db = 0
        occupied_beds_db = 0
        available_beds_db = 0
        accessible_avail_db = 0
        accessible_total_db = 0
        inventory_conflicts = 0

        for h in hostels_qs:
            stats = bed_by_hostel.get(h['id'])
            ht = stats['total'] if stats else 0
            ho = stats['occupied'] if stats else 0
            ha = stats['available'] if stats else 0
            total_beds_db += ht
            occupied_beds_db += ho
            available_beds_db += ha
            if stats:
                accessible_avail_db += stats['accessible_avail'] or 0
                accessible_total_db += stats['accessible_total'] or 0
                inventory_conflicts += stats['conflicts'] or 0
            hpct = round((ho / ht) * 100) if ht > 0 else (h['occupancy_percent'] or 0)
            hostel_bars.append({
                'name': h['name'],
                'occupancy_percent': hpct,
                'total_beds': ht if ht > 0 else h['total_beds'],
                'occupied_beds': ho,
            })

        if total_beds_db > 0:
            total_beds = total_beds_db
            occupied_beds = occupied_beds_db
            available_beds = available_beds_db
        else:
            total_beds = sum(h['total_beds'] for h in hostels_qs)
            available_beds = sum(h['beds_available'] for h in hostels_qs)
            occupied_beds = max(0, total_beds - available_beds)

        occupancy_pct = round((occupied_beds / total_beds) * 100, 1) if total_beds else 0.0
        accessible_count = accessible_avail_db or accessible_total_db or 0

        # Single aggregate query for all Application KPIs
        week_ago = timezone.now() - timedelta(days=7)
        app_agg = Application.objects.aggregate(
            total=Count('id'),
            this_week=Count('id', filter=Q(submitted_at__gte=week_ago)),
            pending=Count('id', filter=Q(status__in=['submitted', 'under_review'])),
            missing_docs=Count('id', filter=Q(document_verified=False) & ~Q(status='in_progress')),
        )
        app_count = app_agg['total'] or 0
        apps_this_week = app_agg['this_week'] or 0
        pending_review = app_agg['pending'] or 0
        missing_docs_count = app_agg['missing_docs'] or 0

        latest_draft = (
            AllocationRun.objects.exclude(status='published')
            .order_by('-created_at')
            .values('run_id', 'exceptions_count')
            .first()
        )
        draft_exceptions = latest_draft['exceptions_count'] if latest_draft else 0
        draft_run_id = latest_draft['run_id'] if latest_draft else None

        attention_total = draft_exceptions + pending_review + inventory_conflicts

        cycles_rows = list(
            AllocationCycle.objects.order_by('-is_active', '-window_open')
            .values('academic_year', 'is_active')
        )
        active_cycle_year = next(
            (c['academic_year'] for c in cycles_rows if c['is_active']),
            cycles_rows[0]['academic_year'] if cycles_rows else '2025/26',
        )
        all_cycles = [c['academic_year'] for c in cycles_rows] or [active_cycle_year]

        recent_logs_qs = list(AuditLog.objects.order_by('-timestamp')[:5])
        recent_logs_serialized = [
            {
                'action': log.action,
                'actor': log.actor,
                'time_ago': f"{timesince(log.timestamp)} ago",
            }
            for log in recent_logs_qs
        ]

        snapshot = {
            'hostels': hostel_bars,
            'hostel_count': len(hostels_qs),
            'total_beds': f"{total_beds:,}",
            'occupied_beds': f"{occupied_beds:,}",
            'available_beds': f"{available_beds:,}",
            'accessible_count': accessible_count,
            'occupancy_pct': occupancy_pct,
            'applications_count': f"{app_count:,}",
            'apps_this_week': apps_this_week,
            'pending_review': pending_review,
            'missing_docs_count': missing_docs_count,
            'draft_run_id': draft_run_id,
            'draft_exceptions': draft_exceptions,
            'inventory_conflicts': inventory_conflicts,
            'attention_total': attention_total,
            'active_cycle_year': active_cycle_year,
            'cycle_years': all_cycles,
            'recent_logs': recent_logs_qs,
            'recent_logs_serialized': recent_logs_serialized,
        }
        cache.set('admin_overview_live_snapshot', snapshot, 60)

    result = dict(snapshot)
    result.update({
        'date_label': date_label,
        'greeting': greeting,
        'admin_display_name': display_name,
        'updated_at': now.strftime('%H:%M:%S'),
    })
    return result


@admin_required
def admin_overview(request):
    ctx = get_base_context(request, 'admin-overview', is_admin=True)
    ctx.update(_compute_admin_overview_metrics(request.user))
    return render(request, 'admin_panel/admin_overview.html', ctx)


@admin_required
def api_admin_overview_live(request):
    metrics = _compute_admin_overview_metrics(request.user)
    metrics.pop('recent_logs', None)
    return JsonResponse({'status': 'success', 'data': metrics})

@admin_required
def bedmap_view(request):
    all_hostels = list(Hostel.objects.filter(is_active=True).order_by('name'))
    requested_slug = request.GET.get('hostel', '').strip()
    profile = getattr(request.user, 'profile', None)

    selected_hostel = None
    if requested_slug:
        selected_hostel = next((h for h in all_hostels if h.slug == requested_slug), None)
    if not selected_hostel and profile and profile.role == 'warden' and profile.assigned_hostel:
        selected_hostel = profile.assigned_hostel
    if not selected_hostel:
        selected_hostel = next((h for h in all_hostels if h.name == 'Boys Hostel 1'), None) or (all_hostels[0] if all_hostels else None)

    cache_key = f"bedmap_hostel_inventory_{selected_hostel.id}" if selected_hostel else 'cedar_house_full_inventory'
    hostel_data = cache.get(cache_key)

    if not hostel_data:
        all_rooms = (
            list(
                Room.objects.filter(hostel=selected_hostel)
                .prefetch_related('beds__assigned_student')
                .order_by('floor_number', 'room_number')
            )
            if selected_hostel else []
        )

        # Dynamically discover all floors for this hostel
        available_floors = []
        seen_floors = set()
        for r in all_rooms:
            if r.floor not in seen_floors:
                seen_floors.add(r.floor)
                available_floors.append(r.floor)
        if not available_floors:
            available_floors = ['Floor 1']

        rooms_by_floor = {f_name: [] for f_name in available_floors}
        rooms_data = {}
        floor_metrics = {}

        for f_name in available_floors:
            f_rooms = [r for r in all_rooms if r.floor == f_name]
            rooms_by_floor[f_name] = f_rooms

            total_beds = 0
            available_count = 0
            occupied_count = 0
            reserved_count = 0
            accessible_count = 0

            for r in f_rooms:
                beds_list = []
                for b in sorted(r.beds.all(), key=lambda x: x.bed_letter):
                    total_beds += 1
                    if b.status == 'available':
                        available_count += 1
                    elif b.status == 'occupied':
                        occupied_count += 1
                    elif b.status == 'reserved':
                        reserved_count += 1
                    if b.is_accessible or r.is_accessible:
                        accessible_count += 1

                    st_name = b.assigned_student.name if b.assigned_student else None
                    st_id = b.assigned_student.student_id if b.assigned_student else None

                    beds_list.append({
                        'letter': b.bed_letter,
                        'status': b.status,
                        'student_name': st_name,
                        'student_id': st_id,
                    })

                rooms_data[r.room_number] = {
                    'room_number': r.room_number,
                    'floor': r.floor,
                    'wing': r.wing,
                    'room_type': r.room_type,
                    'gender': r.gender,
                    'access': r.access_type,
                    'beds': beds_list,
                }

            floor_metrics[f_name] = {
                'total_beds': total_beds,
                'available_count': available_count,
                'occupied_count': occupied_count,
                'reserved_count': reserved_count,
                'accessible_count': accessible_count,
            }

        active_run = AllocationRun.objects.order_by('-created_at').first()
        run_id = active_run.run_id if active_run else 'No active run'

        draft_assigned_codes = set()
        if active_run:
            for lbl in active_run.records.values_list('assigned_bed_label', flat=True):
                m = re.search(r'([A-Z0-9]+-\d+)\s*([A-D])?', lbl)
                if m:
                    room_no = m.group(1)
                    letter = m.group(2) if m.group(2) else 'A'
                    draft_assigned_codes.add(f"{room_no}{letter}")

        vacant_beds_qs = (
            Bed.objects.filter(status='available', assigned_student__isnull=True)
            .select_related('room', 'room__hostel')
            .order_by('room__hostel__name', 'room__floor', 'room__room_number', 'bed_letter')
        )

        all_vacant = [
            b for b in vacant_beds_qs
            if f"{b.room.room_number}{b.bed_letter}" not in draft_assigned_codes
        ]

        hostel_data = {
            'hostel': selected_hostel,
            'available_floors': available_floors,
            'all_rooms': all_rooms,
            'rooms_by_floor': rooms_by_floor,
            'rooms_data_json': json.dumps(rooms_data),
            'floor_metrics': floor_metrics,
            'floor_metrics_json': json.dumps(floor_metrics),
            'run_id': run_id,
            'available_target_beds': all_vacant,
        }
        cache.set(cache_key, hostel_data, 300)

    available_floors = hostel_data['available_floors']
    requested_floor = request.GET.get('floor', '').strip()
    if requested_floor in available_floors:
        floor = requested_floor
    elif 'Floor 2' in available_floors and not requested_slug:
        floor = 'Floor 2'
    else:
        floor = available_floors[0]

    f_metrics = hostel_data['floor_metrics'].get(floor, {
        'total_beds': 0, 'available_count': 0, 'occupied_count': 0, 'reserved_count': 0, 'accessible_count': 0
    })
    rooms_for_floor = hostel_data['rooms_by_floor'].get(floor, [])

    cedar = hostel_data['hostel']
    all_vacant = hostel_data.get('available_target_beds', [])
    same_hostel_same_floor = [b for b in all_vacant if cedar and b.room.hostel_id == cedar.id and b.room.floor == floor]
    same_hostel_other_floor = [b for b in all_vacant if cedar and b.room.hostel_id == cedar.id and b.room.floor != floor]
    other_hostels = [b for b in all_vacant if not cedar or b.room.hostel_id != cedar.id]
    available_target_beds = same_hostel_same_floor + same_hostel_other_floor + other_hostels

    all_r = hostel_data.get('all_rooms', [])
    initial_room = rooms_for_floor[0] if rooms_for_floor else (all_r[0] if all_r else None)

    ctx = get_base_context(request, 'bedmap', is_admin=True)
    ctx.update({
        'all_hostels': all_hostels,
        'hostel': cedar,
        'cedar': cedar,
        'available_floors': available_floors,
        'floor': floor,
        'rooms': rooms_for_floor,
        'all_rooms': hostel_data.get('all_rooms', rooms_for_floor),
        'initial_room': initial_room,
        'rooms_data_json': hostel_data['rooms_data_json'],
        'floor_metrics_json': hostel_data.get('floor_metrics_json', '{}'),
        'total_beds': f_metrics['total_beds'],
        'available_count': f_metrics['available_count'],
        'occupied_count': f_metrics['occupied_count'],
        'reserved_count': f_metrics['reserved_count'],
        'accessible_count': f_metrics['accessible_count'],
        'active_run_id': hostel_data['run_id'],
        'available_target_beds': available_target_beds,
    })
    return render(request, 'admin_panel/bedmap.html', ctx)

@admin_required
def draft_review(request):
    runs_cache = cache.get('admin_runs_list')
    if not runs_cache:
        runs_cache = list(AllocationRun.objects.order_by('-created_at'))
        cache.set('admin_runs_list', runs_cache, 120)
    runs = runs_cache

    run_id = request.GET.get('run_id')
    if run_id:
        run = next((r for r in runs if r.run_id == run_id), runs[0] if runs else None)
    else:
        run = runs[0] if runs else None

    filter_status = request.GET.get('filter', 'all')
    search = request.GET.get('q', '').strip()

    run_cache_key = f"draft_run_records_{run.run_id if run else 'none'}"
    run_records_data = cache.get(run_cache_key)
    if not run_records_data and run:
        all_records = list(AllocationRecord.objects.filter(run=run).select_related('student', 'run'))

        draft_assigned_codes = set()
        for rec in all_records:
            m = re.search(r'([A-Z]-\d+)\s*([A-C])?', rec.assigned_bed_label)
            if m:
                room_no = m.group(1)
                letter = m.group(2) if m.group(2) else 'A'
                draft_assigned_codes.add(f"{room_no}{letter}")

        vacant_beds_qs = (
            Bed.objects.filter(status='available', assigned_student__isnull=True)
            .select_related('room', 'room__hostel')
            .order_by('room__hostel__name', 'room__floor', 'room__room_number', 'bed_letter')
        )
        vacant_beds = [
            b for b in vacant_beds_qs
            if f"{b.room.room_number}{b.bed_letter}" not in draft_assigned_codes
        ]

        run_records_data = {
            'all_records': all_records,
            'total_records': len(all_records),
            'clear_records': sum(1 for r in all_records if r.status == 'clear'),
            'exception_records': sum(1 for r in all_records if r.status == 'exception'),
            'vacant_beds': vacant_beds,
        }
        cache.set(run_cache_key, run_records_data, 180)
    elif not run:
        run_records_data = {
            'all_records': [],
            'total_records': 0,
            'clear_records': 0,
            'exception_records': 0,
            'vacant_beds': [],
        }

    records_filtered = run_records_data['all_records']
    if filter_status in ['clear', 'exception']:
        records_filtered = [r for r in records_filtered if r.status == filter_status]
    if search:
        search_lower = search.lower()
        records_filtered = [r for r in records_filtered if search_lower in (r.student.name.lower() if r.student else '')]

    ctx = get_base_context(request, 'draft', is_admin=True)
    ctx.update({
        'run': run,
        'runs': runs,
        'records': records_filtered,
        'filter_status': filter_status,
        'search_query': search,
        'total_records': run_records_data['total_records'],
        'clear_records': run_records_data['clear_records'],
        'exception_records': run_records_data['exception_records'],
        'vacant_beds': run_records_data['vacant_beds'],
    })
    return render(request, 'admin_panel/draft_review.html', ctx)

@admin_required
def runs_view(request):
    runs_cache = cache.get('admin_runs_list')
    if not runs_cache:
        runs_cache = list(AllocationRun.objects.order_by('-created_at'))
        cache.set('admin_runs_list', runs_cache, 120)
    runs = runs_cache

    run_id = request.GET.get('run_id')
    if run_id:
        run = next((r for r in runs if r.run_id == run_id), runs[0] if runs else None)
    else:
        run = runs[0] if runs else None

    ctx = get_base_context(request, 'runs', is_admin=True)
    ctx.update({
        'run': run,
        'runs': runs,
    })
    return render(request, 'admin_panel/runs.html', ctx)

@admin_required
def create_run_view(request):
    if request.method != 'POST':
        return redirect('runs')

    title = request.POST.get('title', '').strip() or 'Cycle 2025/26 Draft Allocation'
    strategy = request.POST.get('strategy', 'deterministic_heuristic')
    seed = request.POST.get('seed', '').strip()
    cycle_id = request.POST.get('cycle_id', '').strip() or None

    if not seed:
        random_hex = ''.join(random.choices(string.hexdigits.upper()[:16], k=6))
        seed = f"NST-{random_hex}"

    # Calculate next sequential run_id
    existing_runs = AllocationRun.objects.all()
    max_num = 4
    for r in existing_runs:
        match = re.search(r'AR-\d+-(\d+)', r.run_id)
        if match:
            max_num = max(max_num, int(match.group(1)))

    next_num = max_num + 1
    run_id = f"AR-2025-{next_num:02d}"
    while AllocationRun.objects.filter(run_id=run_id).exists():
        next_num += 1
        run_id = f"AR-2025-{next_num:02d}"

    cycle = (
        AllocationCycle.objects.filter(cycle_id=cycle_id).first()
        if cycle_id else AllocationCycle.objects.filter(is_active=True).first()
    )
    params = {'strategy': strategy, 'seed': seed}

    new_run = AllocationRun.objects.create(
        run_id=run_id,
        cycle=cycle,
        title=title,
        status='draft',
        reproducibility_seed=seed,
        progress_percent=0,
        parameters=params,
        allocated_count=0,
        top_preference_percent=0.0,
        waitlisted_count=0,
        exceptions_count=0,
        validation_status='Running',
        created_at=timezone.now(),
    )

    actor_name = request.user.get_full_name() or request.user.username or 'Dr. Sarah Moore'
    AuditLog.objects.create(
        action=f"Dispatched draft allocation run {new_run.run_id} ({new_run.title}) with seed {new_run.reproducibility_seed}",
        actor=actor_name,
        entity_type='AllocationRun',
        entity_id=new_run.run_id,
        after_state={'seed': seed, 'strategy': strategy},
    )

    from housing.tasks import execute_allocation_run_task
    try:
        async_res = execute_allocation_run_task.delay(
            run_id=new_run.run_id,
            cycle_id=cycle.cycle_id if cycle else None,
            seed=seed,
            parameters=params,
            actor_name=actor_name,
        )
        AllocationRun.objects.filter(pk=new_run.pk).update(celery_task_id=str(async_res.id or ''))
    except Exception:
        # Graceful fallback when Redis broker is not running locally
        execute_allocation_run_task.apply(
            kwargs={
                'run_id': new_run.run_id,
                'cycle_id': cycle.cycle_id if cycle else None,
                'seed': seed,
                'parameters': params,
                'actor_name': actor_name,
            }
        )

    invalidate_allocation_caches()
    messages.success(request, f"Draft allocation run {new_run.run_id} ({new_run.title}) dispatched with seed {seed}.")
    return redirect(f"{reverse('runs')}?run_id={new_run.run_id}")


@admin_required
def api_run_progress(request, run_id):
    """Returns live progress and metrics for an AllocationRun (for Admin Runs UI polling)."""
    run = get_object_or_404(AllocationRun, run_id=run_id)
    return JsonResponse({
        'run_id': run.run_id,
        'status': run.status,
        'progress_percent': run.progress_percent,
        'celery_task_id': run.celery_task_id,
        'allocated_count': run.allocated_count,
        'waitlisted_count': run.waitlisted_count,
        'top_preference_percent': float(run.top_preference_percent),
        'exceptions_count': run.exceptions_count,
        'validation_status': run.validation_status,
        'seed': run.reproducibility_seed,
    })

@admin_required
def applications_view(request):
    from django.db.models import Count
    current_filter = request.GET.get('filter', 'all')
    search_query = request.GET.get('q', '').strip()
    from housing.views import get_applications_list
    apps_list = get_applications_list(filter_val=current_filter, search_query=search_query)

    total_apps = Application.objects.count()
    verified_count = Application.objects.filter(
        status__in=['allocated', 'submitted'],
        student__eligibility_status='Verified'
    ).count()
    under_review_count = Application.objects.filter(status__in=['submitted', 'under_review']).count()
    special_count = Application.objects.filter(quota='Special Accommodations').count()

    quota_rows = Application.objects.values('quota').annotate(count=Count('id')).order_by('-count')
    quota_cards = []
    for row in quota_rows:
        cnt = row['count']
        pct = round((cnt / total_apps) * 100, 1) if total_apps else 0.0
        quota_cards.append({
            'label': row['quota'] or 'General Merit',
            'count': cnt,
            'pct': pct,
        })

    ctx = get_base_context(request, 'applications', is_admin=True)
    ctx.update({
        'applications_list': apps_list,
        'current_filter': current_filter,
        'search_query': search_query,
        'total_applications': total_apps,
        'verified_count': verified_count,
        'under_review_count': under_review_count,
        'special_count': special_count,
        'quota_cards': quota_cards,
    })
    return render(request, 'admin_panel/applications.html', ctx)

@admin_required
def waiting_list_view(request):
    from housing.models import WaitlistEntry
    current_filter = request.GET.get('filter', 'all')
    search_query = request.GET.get('q', '').strip()
    from housing.views import get_waitlist_items
    waitlist_items = get_waitlist_items(filter_val=current_filter, search_query=search_query)

    all_entries = WaitlistEntry.objects.all()
    total_waitlisted = all_entries.count()
    tier1_count = all_entries.filter(tier=1).count()
    tier2_count = all_entries.filter(tier=2).count()
    tier3_count = all_entries.filter(tier=3).count()
    pending_offers_count = all_entries.filter(status='offered').count()
    placed_count = all_entries.filter(status='placed').count()
    total_apps = Application.objects.count()
    waitlist_pct = round((total_waitlisted / total_apps) * 100, 1) if total_apps else 0.0
    latest_run = AllocationRun.objects.order_by('-created_at').first()

    ctx = get_base_context(request, 'waiting', is_admin=True)
    ctx.update({
        'waitlist_items': waitlist_items,
        'current_filter': current_filter,
        'search_query': search_query,
        'total_waitlisted': total_waitlisted,
        'tier1_count': tier1_count,
        'tier2_count': tier2_count,
        'tier3_count': tier3_count,
        'pending_offers_count': pending_offers_count,
        'placed_count': placed_count,
        'waitlist_pct': waitlist_pct,
        'active_run_id': latest_run.run_id if latest_run else 'No active run',
    })
    return render(request, 'admin_panel/waiting_list.html', ctx)

@admin_required
def placeholder_view(request, section):
    if section == 'applications':
        return applications_view(request)
    elif section in ('waiting', 'waitlist'):
        return waiting_list_view(request)
    elif section == 'reports':
        return reports_view(request)
    elif section == 'audit':
        return audit_view(request)

    ctx = get_base_context(request, section, is_admin=True)
    ctx.update({
        'section_name': section.replace('-', ' ').title(),
    })
    return render(request, 'admin_panel/placeholder.html', ctx)

@admin_required
def reports_view(request):
    ctx = get_base_context(request, 'reports', is_admin=True)

    # Signal-invalidated 60s cache (cleared immediately on any DB write via housing/signals.py)
    report_snapshot = cache.get('admin_reports_snapshot')
    if report_snapshot is None:
        from django.db.models import Count, Q
        from housing.models import WaitlistEntry

        hostels_qs = list(
            Hostel.objects.filter(is_active=True)
            .order_by('name')
            .values('id', 'name', 'room_summary')
        )
        # Single GROUP BY query replaces N+1 per-hostel Bed aggregates
        bed_by_hostel = {
            row['room__hostel_id']: row
            for row in Bed.objects.values('room__hostel_id').annotate(
                total=Count('id'),
                occupied=Count('id', filter=Q(status='occupied')),
                available=Count('id', filter=Q(status='available')),
                accessible=Count('id', filter=Q(is_accessible=True)),
            )
        }

        hostels_data = []
        db_occupancy_by_hostel = []
        for h in hostels_qs:
            agg = bed_by_hostel.get(h['id']) or {}
            t = agg.get('total') or 0
            o = agg.get('occupied') or 0
            a = agg.get('available') or 0
            acc = agg.get('accessible') or 0
            pct = round((o / t) * 100, 1) if t else 0.0
            hostels_data.append({
                'name': h['name'],
                'type': h['room_summary'] or 'Campus Residence',
                'total': t,
                'occupied': o,
                'avail': a,
                'pct': pct,
                'accessible': acc,
            })
            db_occupancy_by_hostel.append({
                'name': h['name'], 'total': t, 'occupied': o,
                'available': a, 'accessible': acc, 'pct': pct,
            })

        total_cap = sum(h['total'] for h in hostels_data)
        total_occ = sum(h['occupied'] for h in hostels_data)
        total_avail = sum(h['avail'] for h in hostels_data)
        overall_pct = round((total_occ / total_cap) * 100, 1) if total_cap else 0.0

        db_occupancy_by_room_type = list(
            Bed.objects.values('room__room_type').annotate(
                total=Count('id'),
                occupied=Count('id', filter=Q(status='occupied')),
            ).order_by('room__room_type')
        )

        # Single aggregate query for AllocationRecord preference breakdown
        rec_agg = AllocationRecord.objects.aggregate(
            total=Count('id'),
            first=Count('id', filter=Q(preference_matched='1st choice')),
            second=Count('id', filter=Q(preference_matched='2nd choice')),
            third=Count('id', filter=Q(preference_matched='3rd choice')),
        )
        total_recs = rec_agg['total'] or 0
        first_recs = rec_agg['first'] or 0
        second_recs = rec_agg['second'] or 0
        third_recs = rec_agg['third'] or 0
        db_first_choice_rate = round((first_recs / total_recs) * 100, 1) if total_recs else 0.0
        db_second_choice_rate = round((second_recs / total_recs) * 100, 1) if total_recs else 0.0
        db_third_choice_rate = round((third_recs / total_recs) * 100, 1) if total_recs else 0.0

        db_overrides_by_warden = list(
            Override.objects.values('overridden_by__username')
            .annotate(count=Count('id'))
            .order_by('-count')
        )

        db_waitlist_movement = dict(
            WaitlistEntry.objects.values_list('status').annotate(c=Count('id'))
        )

        acc_apps = Application.objects.filter(accessibility_required=True).count()
        acc_assigned = AllocationRecord.objects.filter(
            student__applications__accessibility_required=True,
            bed__is_accessible=True,
        ).distinct().count()
        db_accessibility_pct = round((acc_assigned / acc_apps) * 100, 1) if acc_apps else 100.0

        db_yoy_runs = list(
            AllocationRun.objects.order_by('-created_at')
            .values('run_id', 'title', 'status', 'allocated_count', 'top_preference_percent', 'waitlisted_count')[:5]
        )

        report_snapshot = {
            'hostels_data': hostels_data,
            'total_cap': f"{total_cap:,}",
            'total_occ': f"{total_occ:,}",
            'total_avail': f"{total_avail:,}",
            'overall_pct': overall_pct,
            'pref_first_pct': db_first_choice_rate,
            'pref_first_count': f"{first_recs:,}",
            'pref_second_pct': db_second_choice_rate,
            'pref_second_count': f"{second_recs:,}",
            'pref_third_pct': db_third_choice_rate,
            'pref_third_count': f"{third_recs:,}",
            'overrides_total': sum(r['count'] for r in db_overrides_by_warden),
            'accessibility_requests': acc_apps,
            'accessibility_allocated': acc_assigned,
            'accessibility_compliance_pct': db_accessibility_pct,
            'avg_turnaround_days': 0.0,
            'benchmark_reduction_pct': 0.0,
            'db_occupancy_by_hostel': db_occupancy_by_hostel,
            'db_occupancy_by_room_type': db_occupancy_by_room_type,
            'db_overrides_by_warden': db_overrides_by_warden,
            'db_waitlist_movement': db_waitlist_movement,
            'db_yoy_runs': db_yoy_runs,
        }
        cache.set('admin_reports_snapshot', report_snapshot, 60)

    ctx.update(report_snapshot)
    return render(request, 'admin_panel/reports.html', ctx)

@admin_required
def audit_view(request):
    search_q = request.GET.get('q', '').strip()
    action_filter = request.GET.get('action', 'all').strip()

    logs_qs = AuditLog.objects.all().order_by('-timestamp')
    if search_q:
        logs_qs = logs_qs.filter(action__icontains=search_q) | logs_qs.filter(actor__icontains=search_q)

    logs_list = []
    for l in logs_qs[:50]:
        hash_seed = f"{l.id}:{l.actor}:{l.action}:{l.timestamp}"
        digest = hashlib.sha256(hash_seed.encode('utf-8')).hexdigest()[:16].upper()
        logs_list.append({
            'id': l.id,
            'action': l.action,
            'actor': l.actor,
            'timestamp': l.timestamp,
            'hash_digest': f"SHA256-{digest}",
        })

    ctx = get_base_context(request, 'audit', is_admin=True)
    ctx.update({
        'audit_logs': logs_list,
        'total_count': logs_qs.count(),
        'search_q': search_q,
        'action_filter': action_filter,
    })
    return render(request, 'admin_panel/audit.html', ctx)

@admin_required
@require_POST
def publish_run_view(request, run_id):
    run = get_object_or_404(AllocationRun, run_id=run_id)
    if run.status == 'published':
        messages.info(request, f"Allocation run {run.run_id} is already published.")
        return redirect(f"{reverse('runs')}?run_id={run.run_id}")

    notes = request.POST.get('approval_notes', 'All constraints validated; verified accessible beds and roommate preferences.')
    role = request.POST.get('approver_role', 'Head Warden & Dean of Student Welfare')

    sig_raw = f"{run.run_id}:{request.user.username}:{run.reproducibility_seed}:{timezone.now().isoformat()}"
    digital_signature = f"SHA256-{hashlib.sha256(sig_raw.encode('utf-8')).hexdigest()[:24].upper()}"

    # Governance check & atomic state transition
    approver_name = request.user.get_full_name() or request.user.username
    with transaction.atomic():
        approval, created = AllocationApproval.objects.get_or_create(
            run=run,
            defaults={
                'approved_by': approver_name,
                'approver_role': role,
                'approval_notes': notes,
                'is_published': True,
                'digital_signature': digital_signature
            }
        )
        if not created:
            approval.is_published = True
            approval.digital_signature = digital_signature
            approval.approval_notes = notes
            approval.save()

        run.status = 'published'
        run.save(update_fields=['status'])

        # Issue official AllocationLetter for students
        records = run.records.select_related('student').all()
        if not records.exists():
            records = AllocationRecord.objects.all()

        for rec in records:
            student = rec.student
            if not student:
                continue

            hostel_name = "Boys Hostel 1"
            room_num = "C-214"
            bed_letter = "A"
            if rec.assigned_bed_label:
                parts = rec.assigned_bed_label.split('·')
                if len(parts) >= 2:
                    hostel_name = parts[0].strip()
                    if "House" not in hostel_name and "Hall" not in hostel_name and "Court" not in hostel_name and "Residence" not in hostel_name and "Lodge" not in hostel_name:
                        hostel_name = f"{hostel_name} House"
                    room_part = parts[1].strip()
                    m = re.search(r'([A-Z]-\d+)\s*([A-C])?', room_part)
                    if m:
                        room_num = m.group(1)
                        bed_letter = m.group(2) if m.group(2) else "A"

            letter_id = f"LET-2025-{student.student_id.split('-')[-1]}"
            AllocationLetter.objects.update_or_create(
                student=student,
                run=run,
                defaults={
                    'letter_id': letter_id,
                    'hostel_name': hostel_name,
                    'room_number': room_num,
                    'bed_letter': bed_letter,
                    'room_type': 'Single Ensuite',
                    'fee_category': 'Standard Academic',
                    'move_in_date': '20 October 2025',
                }
            )

            Application.objects.filter(student=student).update(status='allocated')

        # Audit Log
        actor_name = request.user.get_full_name() or request.user.username or 'Dr. Sarah Moore'
        AuditLog.objects.create(
            action=f"Formally approved & published allocation run {run.run_id} (Signature: {digital_signature})",
            actor=actor_name
        )

        invalidate_allocation_caches()

    # Socket.IO Real-Time Broadcast
    try:
        from housing.sockets import broadcast_notification, sio
        broadcast_notification(
            title="Allocation Run Published!",
            message=f"Run {run.run_id} ({run.title}) is now published. Official allocation letters released.",
            level="success",
            target_role="all"
        )
        sio.emit('new_activity', {
            'actor': actor_name,
            'action': f"Approved and published run {run.run_id}",
            'time': "Just now"
        })
    except Exception:
        pass

    messages.success(request, f"Allocation Run {run.run_id} has been formally approved and published! Official letters have been issued to students.")
    return redirect(f"{reverse('runs')}?run_id={run.run_id}")

@admin_required
def profile_view(request):
    profile = getattr(request.user, 'profile', None)
    if not profile:
        profile, _ = UserProfile.objects.get_or_create(user=request.user, defaults={'role': 'admin', 'title': 'Head Warden'})
        
    success_msg = None
    error_msg = None

    if request.method == 'POST':
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        email = request.POST.get('email', '').strip()
        title = request.POST.get('title', '').strip()
        phone = request.POST.get('phone', '').strip()
        department = request.POST.get('department', '').strip()
        office_location = request.POST.get('office_location', '').strip()
        
        current_password = request.POST.get('current_password', '').strip()
        new_password = request.POST.get('new_password', '').strip()
        confirm_password = request.POST.get('confirm_password', '').strip()

        if new_password:
            if not current_password:
                error_msg = 'Please enter your current password to set a new password.'
            elif not request.user.check_password(current_password):
                error_msg = 'Current password does not match our records.'
            elif len(new_password) < 6:
                error_msg = 'New password must be at least 6 characters long.'
            elif new_password != confirm_password:
                error_msg = 'New password and confirmation do not match.'
            else:
                request.user.set_password(new_password)
                request.user.save()
                update_session_auth_hash(request, request.user)

        if not error_msg:
            if first_name is not None:
                request.user.first_name = first_name
            if last_name is not None:
                request.user.last_name = last_name
            if email:
                request.user.email = email
            request.user.save()

            if title:
                profile.title = title
            if phone:
                profile.phone = phone
            if department:
                profile.department = department
            if office_location:
                profile.office_location = office_location
            profile.save()

            success_msg = 'Administrator profile details updated successfully!'

    ctx = get_base_context(request, 'admin-profile', is_admin=True)
    ctx.update({
        'admin_profile': profile,
        'success_msg': success_msg,
        'error_msg': error_msg,
    })
    return render(request, 'admin_panel/profile.html', ctx)

# ==================== AJAX APIs ====================

def _check_warden_hostel_scope(user, target_hostel):
    """
    Enforce P03 role scoping:
    - dean: read-only, never allowed to mutate
    - warden: restricted to their own assigned_hostel
    - chief_warden, hostel_admin, sys_admin, superuser: cross-hostel access
    Returns (allowed: bool, error_message: str).
    """
    if user.is_superuser:
        return True, ''
    profile = getattr(user, 'profile', None)
    if not profile:
        return (True, '') if user.is_staff else (False, 'Admin privileges required')
    if profile.role == 'dean':
        return False, 'Dean of Student Welfare has read-only access and cannot perform mutations.'
    if profile.role == 'warden':
        if target_hostel and profile.assigned_hostel_id and target_hostel.id != profile.assigned_hostel_id:
            return (
                False,
                f"Warden scope violation: you are assigned to {profile.assigned_hostel.name}. "
                f"Escalate cross-hostel changes for {target_hostel.name} to the Chief Warden."
            )
    if profile.can_mutate():
        return True, ''
    return False, 'Admin privileges required'


@require_POST
def api_draft_override(request):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)
    allowed, scope_err = _check_warden_hostel_scope(request.user, None)
    if not allowed:
        return JsonResponse({'error': scope_err}, status=403)
    try:
        body = json.loads(request.body.decode('utf-8'))
        record_id = body.get('record_id')
        new_bed_label = body.get('new_bed', 'Boys Hostel 1 · C-216A')
        reason = (body.get('reason') or '').strip()

        if not reason:
            return JsonResponse({'success': False, 'error': 'A mandatory override reason is required.'}, status=400)

        record = AllocationRecord.objects.select_related('run', 'student', 'bed__room__hostel').get(id=record_id) if record_id else AllocationRecord.objects.select_related('run', 'student', 'bed__room__hostel').filter(status='exception').first()
        if not record:
            return JsonResponse({'success': False, 'error': 'Record not found'}, status=404)

        if record.run.status == 'published':
            return JsonResponse({'success': False, 'error': 'Published allocation runs are immutable and cannot be overridden.'}, status=400)

        # Resolve target Bed object if it exists in inventory
        new_bed_obj = None
        m = re.search(r'([A-Z]-\d+)\s*([A-C])?', new_bed_label)
        if m:
            new_bed_obj = Bed.objects.select_related('room__hostel', 'room__block').filter(
                room__room_number=m.group(1), bed_letter=m.group(2) or 'A'
            ).first()

        # Check warden hostel scoping on current & target hostels
        for h in [record.bed.room.hostel if record.bed_id else None, new_bed_obj.room.hostel if new_bed_obj else None]:
            if h:
                ok, err = _check_warden_hostel_scope(request.user, h)
                if not ok:
                    return JsonResponse({'success': False, 'error': err}, status=403)

        actor_name = request.user.get_full_name() or request.user.username or 'Dr. Sarah Moore'
        old_bed_label = record.assigned_bed_label
        old_bed_obj = record.bed

        with transaction.atomic():
            record.assigned_bed_label = new_bed_label
            if new_bed_obj:
                record.bed = new_bed_obj
            record.override_reason = reason
            record.is_overridden = True
            record.status = 'clear'
            record.save()

            override_obj = Override.objects.create(
                assignment=record,
                old_bed=old_bed_obj,
                new_bed=new_bed_obj,
                reason=reason,
                overridden_by=request.user,
            )

            AuditLog.objects.create(
                action=f"Override applied for {record.student.name}: reallocated from {old_bed_label} to {new_bed_label}",
                actor=actor_name,
                entity_type='Override',
                entity_id=str(override_obj.id),
                before_state={'bed_label': old_bed_label, 'bed_id': old_bed_obj.id if old_bed_obj else None},
                after_state={'bed_label': new_bed_label, 'bed_id': new_bed_obj.id if new_bed_obj else None, 'reason': reason},
            )

        invalidate_allocation_caches()

        try:
            from housing.sockets import broadcast_bed_update, broadcast_allocation_override, broadcast_notification
            broadcast_allocation_override(
                student_name=record.student.name,
                new_bed=new_bed_label,
                old_bed=old_bed_label,
                reason=reason,
                actor=actor_name
            )
            broadcast_bed_update(
                bed_label=new_bed_label,
                status='occupied',
                student_name=record.student.name,
                student_id=record.student.student_id
            )
            broadcast_notification(
                title="Allocation Override Applied",
                message=f"{record.student.name} reallocated to {new_bed_label}",
                level="warning"
            )
        except Exception:
            pass

        return JsonResponse({
            'success': True,
            'record_id': record.id,
            'override_id': override_obj.id,
            'new_bed': new_bed_label,
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=400)


@require_POST
def api_reassign_bed(request):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)
    allowed, scope_err = _check_warden_hostel_scope(request.user, None)
    if not allowed:
        return JsonResponse({'error': scope_err}, status=403)
    try:
        body = json.loads(request.body.decode('utf-8'))
        student_id = body.get('student_id', '').strip() or 'STU-204810'
        from_bed_label = body.get('from_bed', '').strip() or 'Boys Hostel 1 · C-112A'
        target_bed_label = body.get('target_bed', '').strip() or 'Boys Hostel 1 · C-216A · Single'
        run_id = body.get('run_id', '').strip() or 'AR-2025-04'
        constraint_checked = body.get('constraint_checked', True)
        reason = (body.get('reason') or '').strip()
        is_drag_drop = bool(body.get('drag_drop', False))

        if not constraint_checked:
            return JsonResponse({'success': False, 'error': 'Constraint review confirmation required'}, status=400)
        if is_drag_drop and not reason:
            return JsonResponse({'success': False, 'error': 'A mandatory override reason is required for drag-to-reassign.'}, status=400)
        effective_reason = reason or f"Administrative bed reassignment from {from_bed_label} to {target_bed_label}"

        def parse_bed_details(label):
            m = re.search(r'([A-Z]-\d+)\s*([A-C])?', label)
            if m:
                room_no = m.group(1)
                letter = m.group(2) if m.group(2) else 'A'
                return room_no, letter
            return None, None

        from_room_num, from_bed_letter = parse_bed_details(from_bed_label)
        target_room_num, target_bed_letter = parse_bed_details(target_bed_label)

        old_bed = (
            Bed.objects.select_related('room__hostel', 'room__block')
            .filter(room__room_number=from_room_num, bed_letter=from_bed_letter).first()
            if (from_room_num and from_bed_letter) else None
        )
        new_bed = (
            Bed.objects.select_related('room__hostel', 'room__block')
            .filter(room__room_number=target_room_num, bed_letter=target_bed_letter).first()
            if (target_room_num and target_bed_letter) else None
        )

        # Role scoping check for both source and target hostels
        for b_obj in (old_bed, new_bed):
            if b_obj:
                ok, err = _check_warden_hostel_scope(request.user, b_obj.room.hostel)
                if not ok:
                    return JsonResponse({'success': False, 'error': err}, status=403)

        student = Student.objects.filter(student_id=student_id).first()
        if not student and old_bed and old_bed.assigned_student:
            student = old_bed.assigned_student
        if not student:
            student = Student.objects.filter(student_id='STU-204810').first() or Student.objects.first()

        run = AllocationRun.objects.filter(run_id=run_id).first() or AllocationRun.objects.first()
        if run and run.status == 'published':
            return JsonResponse({'success': False, 'error': 'Cannot reassign beds on an already published allocation run.'}, status=400)

        # Hard constraint validation on target bed (capacity, accessibility, gender)
        if new_bed and student:
            if new_bed.status == 'occupied' and new_bed.assigned_student_id and new_bed.assigned_student_id != student.id:
                return JsonResponse({
                    'success': False,
                    'error': f"Hard constraint violation (Capacity): Bed {new_bed.room.room_number}{new_bed.bed_letter} is already occupied."
                }, status=400)

            app = Application.objects.filter(student=student).order_by('-created_at').first()
            if app and app.accessibility_required and not (new_bed.is_accessible or new_bed.room.is_accessible):
                return JsonResponse({
                    'success': False,
                    'error': f"Hard constraint violation (Accessibility): {student.name} requires a step-free accessible bed."
                }, status=400)

            from housing.services.allocation_engine import _gender_compatible, _infer_applicant_gender, _infer_bed_gender_policy
            if not _gender_compatible(_infer_applicant_gender(student, app), _infer_bed_gender_policy(new_bed)):
                return JsonResponse({
                    'success': False,
                    'error': f"Hard constraint violation (Gender Policy): Target block/hostel gender policy does not match {student.name}."
                }, status=400)

        student_display = student.name if student else 'Student'
        run_name = run.run_id if run else 'AR-2025-04'
        actor_name = request.user.get_full_name() or request.user.username or 'Dr. Sarah Moore'
        log_action = f"Reassigned {student_display} from {from_bed_label} to {target_bed_label} (Draft {run_name})"

        with transaction.atomic():
            if old_bed:
                old_bed.status = 'available'
                old_bed.assigned_student = None
                old_bed.save(update_fields=['status', 'assigned_student'])

            if student and target_room_num and target_bed_letter:
                Bed.objects.filter(assigned_student=student).exclude(
                    room__room_number=target_room_num, bed_letter=target_bed_letter
                ).update(status='available', assigned_student=None)

            if new_bed:
                new_bed.status = 'occupied'
                new_bed.assigned_student = student
                new_bed.save(update_fields=['status', 'assigned_student'])

            override_id = None
            if run and student:
                record = AllocationRecord.objects.filter(run=run, student=student).first()
                if not record:
                    record = AllocationRecord.objects.filter(student=student, run__status='draft').first()
                if record:
                    record.assigned_bed_label = target_bed_label
                    if new_bed:
                        record.bed = new_bed
                    record.is_overridden = True
                    record.override_reason = effective_reason
                    record.status = 'clear'
                    record.save()

                    ov = Override.objects.create(
                        assignment=record,
                        old_bed=old_bed,
                        new_bed=new_bed,
                        reason=effective_reason,
                        overridden_by=request.user,
                    )
                    override_id = ov.id

            AuditLog.objects.create(
                action=log_action,
                actor=actor_name,
                entity_type='Override' if override_id else 'Bed',
                entity_id=str(override_id or (new_bed.id if new_bed else '')),
                before_state={'from_bed': from_bed_label, 'old_bed_id': old_bed.id if old_bed else None},
                after_state={'target_bed': target_bed_label, 'new_bed_id': new_bed.id if new_bed else None, 'reason': effective_reason},
            )

            invalidate_allocation_caches()

        try:
            from housing.sockets import broadcast_bed_update, broadcast_notification, sio
            if from_bed_label and from_room_num:
                broadcast_bed_update(bed_label=from_bed_label, status='available', student_name=None, room_number=from_room_num)
            if target_room_num:
                broadcast_bed_update(
                    bed_label=target_bed_label,
                    status='occupied',
                    student_name=student_display,
                    student_id=student.student_id if student else None,
                    room_number=target_room_num
                )
            broadcast_notification(
                title="Bed Reassigned Live",
                message=f"{student_display} reassigned from {from_bed_label} to {target_bed_label}",
                level="info"
            )
            sio.emit('new_activity', {
                'actor': actor_name,
                'action': f"Reassigned {student_display} to {target_bed_label}",
                'time': "Just now"
            })
        except Exception:
            pass

        return JsonResponse({
            'success': True,
            'override_id': override_id,
            'from_bed': from_bed_label,
            'target_bed': target_bed_label,
            'student_name': student_display,
            'student_id': student.student_id if student else student_id,
            'run_id': run_name,
            'message': f"Reassigned {student_display} to {target_bed_label} successfully!"
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=400)


@require_POST
def api_release_bed_vacancy(request, bed_id):
    """Vacates a bed (cancellation/withdrawal/transfer) and triggers M8 automatic waitlist promotion."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)
    bed = get_object_or_404(Bed.objects.select_related('room__hostel', 'room__block'), pk=bed_id)
    ok, err = _check_warden_hostel_scope(request.user, bed.room.hostel)
    if not ok:
        return JsonResponse({'success': False, 'error': err}, status=403)

    reason = request.POST.get('reason', '').strip() or 'Vacancy released by warden'
    actor = request.user.get_full_name() or request.user.username
    from housing.services.waitlist import release_bed_and_promote
    promoted = release_bed_and_promote(bed, actor_name=actor, reason=reason)
    invalidate_allocation_caches()
    return JsonResponse({
        'success': True,
        'bed_id': bed.id,
        'promoted_entry_id': promoted.id if promoted else None,
        'promoted_student': promoted.student.name if promoted else None,
        'offer_bed_label': promoted.offer_bed_label if promoted else None,
    })

@admin_required
def api_get_vacant_beds(request):
    try:
        floor = request.GET.get('floor', 'Floor 2')
        floor_clean = floor.replace(' ', '_')
        cache_key = f"vacant_beds_{floor_clean}"
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return JsonResponse({
                'success': True,
                'count': len(cached_data),
                'vacant_beds': cached_data
            })

        cedar_data = cache.get('cedar_house_full_inventory')
        cedar = cedar_data.get('hostel') if cedar_data else None
        all_vacant = cedar_data.get('available_target_beds') if (cedar_data and cedar_data.get('available_target_beds') is not None) else None

        if all_vacant is None:
            active_run = AllocationRun.objects.order_by('-created_at').first()
            draft_assigned_codes = set()
            if active_run:
                for lbl in active_run.records.values_list('assigned_bed_label', flat=True):
                    m = re.search(r'([A-Z]-\d+)\s*([A-C])?', lbl)
                    if m:
                        room_no = m.group(1)
                        letter = m.group(2) if m.group(2) else 'A'
                        draft_assigned_codes.add(f"{room_no}{letter}")

            if not cedar:
                cedar = Hostel.objects.filter(name='Boys Hostel 1').first() or Hostel.objects.first()

            vacant_beds_qs = (
                Bed.objects.filter(status='available', assigned_student__isnull=True)
                .select_related('room', 'room__hostel')
                .order_by('room__hostel__name', 'room__floor', 'room__room_number', 'bed_letter')
            )

            all_vacant = [
                b for b in vacant_beds_qs
                if f"{b.room.room_number}{b.bed_letter}" not in draft_assigned_codes
            ]

        same_hostel_same_floor = [b for b in all_vacant if b.room.hostel == cedar and b.room.floor == floor]
        same_hostel_other_floor = [b for b in all_vacant if b.room.hostel == cedar and b.room.floor != floor]
        other_hostels = [b for b in all_vacant if b.room.hostel != cedar]
        ordered_vacant = same_hostel_same_floor + same_hostel_other_floor + other_hostels

        beds_data = []
        for b in ordered_vacant:
            short_hostel = b.room.hostel.name.replace(' House', '').replace(' Court', '').replace(' Hall', '').replace(' Residence', '').replace(' Lodge', '')
            beds_data.append({
                'value': f"{short_hostel} · {b.room.room_number}{b.bed_letter} · {b.room.room_type}",
                'label': f"{b.room.hostel.name} · {b.room.room_number}{b.bed_letter} · {b.room.room_type} ({b.room.floor})",
                'room_number': b.room.room_number,
                'bed_letter': b.bed_letter,
                'room_type': b.room.room_type,
                'floor': b.room.floor,
                'hostel': b.room.hostel.name
            })

        cache.set(cache_key, beds_data, 60)

        return JsonResponse({
            'success': True,
            'count': len(beds_data),
            'vacant_beds': beds_data
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)
