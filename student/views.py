import json
from uuid import uuid4
from django.shortcuts import render, get_object_or_404, redirect
from django.http import Http404, HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.contrib.auth import update_session_auth_hash
from django.contrib import messages
from django.core.cache import cache
from django.db import transaction
from django.db.models.functions import Coalesce

from housing.models import (
    Hostel, Room, Bed, Student, Application, ApplicationPreference, AllocationCycle,
    RoommateProfile, RoommateSuggestion,
    AllocationLetter, AllocationRecord, RoomChangeRequest, AllocationRun, AuditLog
)
from housing.decorators import student_required
from housing.services.publication import assignment_details, letter_values
from housing.views import get_base_context, invalidate_student_caches

@student_required
def hostels_view(request):
    student = _allocation_student(request.user)

    from django.db.models import Count, Q
    query = request.GET.get('q', '').strip()
    all_hostels = cache.get('all_hostels_list')
    if not all_hostels:
        all_hostels = list(
            Hostel.objects.filter(is_active=True).annotate(
                live_avail_beds=Count('rooms__beds', filter=Q(rooms__beds__status__in=['available', 'accessible'])),
                live_total_beds=Count('rooms__beds'),
            ).order_by('name')
        )
        for h in all_hostels:
            if h.live_total_beds > 0:
                h.beds_available = h.live_avail_beds
                h.total_beds = h.live_total_beds
        cache.set('all_hostels_list', all_hostels, 120)

    if query:
        q_lower = query.lower()
        hostels_qs = [
            h for h in all_hostels
            if q_lower in h.name.lower() or q_lower in h.location.lower()
        ]
    else:
        hostels_qs = all_hostels

    app = _allocation_application(student)
    preferences = app.preferences.filter(hostel__isnull=False).select_related('hostel') if app else []
    top_pref = preferences[0].hostel.name if preferences else 'None selected'
    top_pref_room = app.room_type_preference if app else 'Not selected'
    is_submitted = bool(app and app.status != 'in_progress')

    now = timezone.now()
    cycle = AllocationCycle.open_at(now).first()
    cycle_status_text = f'{cycle.academic_year} applications open' if cycle else 'Applications closed'

    ctx = get_base_context(request, 'hostels', is_admin=False)
    ctx.update({
        'student': student,
        'application': app,
        'is_submitted': is_submitted,
        'preferences': preferences,
        'top_preference': top_pref,
        'top_preference_room': top_pref_room,
        'preferences_count': len(preferences) if preferences else 0,
        'cycle_status_text': cycle_status_text,
        'application_deadline': cycle.window_close if cycle else None,
        'hostels': hostels_qs,
        'search_query': query,
        'total_available': sum(h.beds_available for h in hostels_qs),
    })
    return render(request, 'student/hostels.html', ctx)

@student_required
def hostel_rooms_view(request, slug):
    all_hostels = list(Hostel.objects.filter(is_active=True).order_by('name'))
    hostel = get_object_or_404(Hostel, slug=slug)
    all_rooms = list(
        Room.objects.filter(hostel=hostel)
        .prefetch_related('beds')
        .order_by('floor_number', 'room_number')
    )

    available_floors = []
    seen_floors = set()
    for r in all_rooms:
        if r.floor not in seen_floors:
            seen_floors.add(r.floor)
            available_floors.append(r.floor)
    if not available_floors:
        available_floors = ['Floor 1']

    requested_floor = request.GET.get('floor', '').strip()
    floor = requested_floor if requested_floor in available_floors else available_floors[0]

    rooms_data = {}
    floor_metrics = {}

    for f_name in available_floors:
        f_rooms = [r for r in all_rooms if r.floor == f_name]
        total_beds = 0
        available_count = 0
        occupied_count = 0
        reserved_count = 0
        accessible_count = 0

        for r in f_rooms:
            beds_list = []
            for b in sorted(r.beds.all(), key=lambda x: x.bed_letter):
                total_beds += 1
                if b.status in ('available', 'accessible'):
                    available_count += 1
                elif b.status == 'occupied':
                    occupied_count += 1
                elif b.status == 'reserved':
                    reserved_count += 1
                if b.status == 'accessible' or b.is_accessible or r.is_accessible:
                    accessible_count += 1

                beds_list.append({
                    'letter': b.bed_letter,
                    'status': b.status,
                    'status_label': b.get_status_display(),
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

    f_metrics = floor_metrics.get(floor, {
        'total_beds': 0, 'available_count': 0, 'occupied_count': 0, 'reserved_count': 0, 'accessible_count': 0
    })
    rooms_for_floor = [r for r in all_rooms if r.floor == floor]
    initial_room = rooms_for_floor[0] if rooms_for_floor else (all_rooms[0] if all_rooms else None)

    ctx = get_base_context(request, 'hostels', is_admin=False)
    ctx.update({
        'all_hostels': all_hostels,
        'hostel': hostel,
        'available_floors': available_floors,
        'floor': floor,
        'rooms': rooms_for_floor,
        'all_rooms': all_rooms,
        'initial_room': initial_room,
        'rooms_data_json': json.dumps(rooms_data),
        'floor_metrics_json': json.dumps(floor_metrics),
        'total_beds': f_metrics['total_beds'],
        'available_count': f_metrics['available_count'],
        'occupied_count': f_metrics['occupied_count'],
        'reserved_count': f_metrics['reserved_count'],
        'accessible_count': f_metrics['accessible_count'],
    })
    return render(request, 'student/hostel_rooms.html', ctx)

@student_required
def roommate_view(request):
    student = _allocation_student(request.user)

    roommate_profile = (
        RoommateProfile.objects.filter(student=student, is_active=True, consented=True).first()
        if student else None
    )
    has_filled_answers = bool(
        roommate_profile and (
            roommate_profile.sleep_schedule
            or roommate_profile.cleanliness
            or roommate_profile.noise_level
        )
    )

    is_completed = has_filled_answers or request.session.get('roommate_quiz_completed', False)
    if not is_completed and student:
        is_completed = AuditLog.objects.filter(
            actor=student.name, action__icontains="Roommate matching quiz completed"
        ).exists()
        if is_completed:
            request.session['roommate_quiz_completed'] = True
    elif has_filled_answers:
        request.session['roommate_quiz_completed'] = True

    saved_answers_payload = {
        'sleep_schedule': roommate_profile.sleep_schedule if roommate_profile else '',
        'cleanliness': roommate_profile.cleanliness if roommate_profile else '',
        'noise_level': roommate_profile.noise_level if roommate_profile else '',
    }

    cache_key = f"student_roommate_data_{student.student_id if student else 'default'}"
    roommate_data = cache.get(cache_key)
    if not roommate_data:
        matches = list(RoommateSuggestion.objects.filter(target_student=student).select_related('suggested_student', 'target_student')) if student else []
        roommate_data = {
            'matches': matches,
            'student': student,
        }
        cache.set(cache_key, roommate_data, 1800)

    ctx = get_base_context(request, 'roommate', is_admin=False)
    ctx.update(roommate_data)
    ctx.update({
        'roommate_profile': roommate_profile,
        'has_filled_answers': has_filled_answers,
        'saved_answers_json': json.dumps(saved_answers_payload),
        'is_completed': is_completed,
        'auto_start': request.GET.get('start') == '1' or request.GET.get('prompt') == '1',
    })
    return render(request, 'student/roommate.html', ctx)

@student_required
@require_POST
def submit_roommate_quiz_view(request):
    student = _allocation_student(request.user)

    sleep_schedule = request.POST.get('sleep_schedule', '10 PM – 12 AM').strip()
    cleanliness = request.POST.get('cleanliness', 'Generally tidy').strip()
    noise_level = request.POST.get('noise_level', 'Low background noise').strip()
    study_habits = request.POST.get('study_habits', 'Quiet in-room study').strip()
    visitor_habits = request.POST.get('visitor_habits', 'Occasional daytime visitors').strip()
    interests = request.POST.get('interests', 'Computer Science · Web Design · Reading').strip()
    if request.POST.get('consent') != 'on':
        return JsonResponse({'status': 'error', 'message': 'Consent is required to save lifestyle answers.'}, status=400)

    if student:
        now = timezone.now()
        rp, created = RoommateProfile.objects.get_or_create(
            student=student,
            defaults={
                'sleep_schedule': sleep_schedule,
                'cleanliness': cleanliness,
                'noise_level': noise_level,
                'study_habits': study_habits,
                'visitor_habits': visitor_habits,
                'interests': interests,
                'consented': True,
                'consented_at': now,
                'is_active': True
            }
        )
        if not created:
            rp.sleep_schedule = sleep_schedule
            rp.cleanliness = cleanliness
            rp.noise_level = noise_level
            rp.study_habits = study_habits
            rp.visitor_habits = visitor_habits
            rp.interests = interests
            rp.consented = True
            rp.consented_at = now
            rp.is_active = True
            rp.save()

        from housing.services.compatibility import recompute_suggestions_for_student
        recompute_suggestions_for_student(student)

        actor_name = request.user.get_full_name() or student.name
        AuditLog.objects.create(
            action=f"Roommate matching quiz completed by {student.name} ({student.student_id})",
            actor=actor_name,
            entity_type='RoommateProfile',
            entity_id=student.student_id,
            after_state={'consented': True},
        )

    request.session['roommate_quiz_completed'] = True
    invalidate_student_caches()

    return JsonResponse({
        'status': 'success',
        'message': 'Roommate matching questionnaire completed successfully.',
        'redirect_url': reverse('roommate')
    })


@student_required
@require_POST
def withdraw_roommate_consent_view(request):
    """P03 Privacy Guarantee: permanently delete a student's lifestyle questionnaire data on request."""
    student = _allocation_student(request.user)

    deleted_profiles = 0
    if student:
        deleted_profiles, _ = RoommateProfile.objects.filter(student=student).delete()
        RoommateSuggestion.objects.filter(target_student=student).delete()
        RoommateSuggestion.objects.filter(suggested_student=student).delete()

        actor_name = request.user.get_full_name() or student.name
        AuditLog.objects.create(
            action=f"Lifestyle questionnaire consent withdrawn and data permanently deleted for {student.name} ({student.student_id})",
            actor=actor_name,
            entity_type='RoommateProfile',
            entity_id=student.student_id,
            after_state={'consented': False, 'deleted': True},
        )

    request.session['roommate_quiz_completed'] = False
    invalidate_student_caches()

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse({
            'status': 'success',
            'deleted': deleted_profiles > 0,
            'message': 'Your lifestyle questionnaire data has been permanently deleted.',
        })
    return redirect('roommate')

@student_required
def application_view(request):
    student = _allocation_student(request.user)

    now = timezone.now()
    active_cycle = AllocationCycle.objects.filter(is_active=True).order_by('-window_open', '-pk').first()
    cycle = AllocationCycle.open_at(now).first()
    if cycle:
        active_cycle = cycle
    is_window_open = cycle is not None
    app = student.applications.filter(cycle=active_cycle).order_by('-created_at').first() if active_cycle else None
    cache_key = f"student_application_data_{student.pk}_{active_cycle.pk if active_cycle else 'none'}"
    app_data = cache.get(cache_key)
    if not app_data:
        preferences = list(app.preferences.filter(hostel__isnull=False).select_related('hostel')) if app else []
        hostels = list(Hostel.objects.filter(is_active=True).order_by('name'))

        name_parts = (student.name or '').split() if student else []
        first_name = name_parts[0] if name_parts else ''
        last_name = ' '.join(name_parts[1:])
        is_submitted = app is not None and app.status in ('submitted', 'under_review', 'allocated')

        app_data = {
            'student': student,
            'first_name': first_name,
            'last_name': last_name,
            'application': app,
            'active_cycle': active_cycle,
            'eligibility_reasons': app.eligibility_reasons if app else [],
            'is_submitted': is_submitted,
            'preferences': preferences,
            'hostels': hostels,
        }
        cache.set(cache_key, app_data, 1800)

    ctx = get_base_context(request, 'application', is_admin=False)
    ctx.update(app_data)
    ctx['is_window_open'] = is_window_open
    return render(request, 'student/application.html', ctx)

@student_required
@require_POST
@transaction.atomic
def submit_application_view(request):
    student = _allocation_student(request.user)

    now = timezone.now()
    cycle = AllocationCycle.open_at(now).first()
    if cycle is None:
        return JsonResponse({'status': 'error', 'message': 'The application window is closed.'}, status=400)

    existing_app = student.applications.filter(cycle=cycle).first()
    if existing_app and existing_app.status == 'allocated':
        return JsonResponse({'status': 'error', 'message': 'This application already has a published allocation.'}, status=400)

    first_name = request.POST.get('first_name', '').strip()
    last_name = request.POST.get('last_name', '').strip()
    programme = request.POST.get('programme', '').strip()
    special_reqs = request.POST.get('special_requirements', '').strip()
    additional_info = request.POST.get('additional_info', '').strip()
    room_pref = request.POST.get('room_pref', 'Single room').strip()
    bathroom_pref = request.POST.get('bathroom_pref', 'Private Ensuite').strip()
    floor_pref = request.POST.get('preferred_floor', 'No preference').strip()
    accessibility_reqs = request.POST.get('accessibility_reqs', '').strip()

    raw_prefs = request.POST.get('hostel_preferences', '')
    ranked_hostel_names = []
    if raw_prefs:
        try:
            parsed = json.loads(raw_prefs)
            if isinstance(parsed, list):
                ranked_hostel_names = parsed
        except Exception:
            ranked_hostel_names = [p.strip() for p in raw_prefs.split(',') if p.strip()]

    if not ranked_hostel_names:
        ranked_hostel_names = request.POST.getlist('preferences[]') or request.POST.getlist('preferences')

    if student:
        full_name = f"{first_name} {last_name}".strip()
        if full_name:
            student.name = full_name
            parts = full_name.split()
            student.avatar_initials = ''.join(p[0].upper() for p in parts[:2])
            if request.user:
                request.user.first_name = first_name
                request.user.last_name = last_name
                try:
                    request.user.save(update_fields=['first_name', 'last_name'])
                except Exception:
                    pass
        if programme:
            student.programme = programme
        student.save()

    notes_parts = []
    if additional_info:
        notes_parts.append(f"Notes: {additional_info}")
    if special_reqs:
        notes_parts.append(f"Special: {special_reqs}")
    if accessibility_reqs:
        notes_parts.append(f"Access: {accessibility_reqs}")
    if bathroom_pref:
        notes_parts.append(f"Bath: {bathroom_pref}")
    if floor_pref and floor_pref != 'No preference':
        notes_parts.append(f"Floor: {floor_pref}")
    notes_combined = " · ".join(notes_parts)

    accessibility_required = bool(accessibility_reqs) or str(request.POST.get('accessibility_required', '')).lower() in ('1', 'true', 'yes', 'on')
    fee_category = request.POST.get('fee_category', 'Standard').strip() or 'Standard'
    uploaded_doc = request.FILES.get('document_file')
    preferred_roommate_id = request.POST.get('preferred_roommate_id', '').strip()
    preferred_roommate = None
    if preferred_roommate_id:
        preferred_roommate = Student.objects.filter(student_id__iexact=preferred_roommate_id).exclude(
            pk=student.pk if student else 0
        ).first()

    raw_room_types = request.POST.get('room_type_preferences', '').strip()
    ranked_room_types = []
    if raw_room_types:
        try:
            parsed_rt = json.loads(raw_room_types)
            if isinstance(parsed_rt, list):
                ranked_room_types = [str(x).strip() for x in parsed_rt if str(x).strip()]
        except Exception:
            ranked_room_types = [x.strip() for x in raw_room_types.split(',') if x.strip()]

    app, created = Application.objects.get_or_create(
        student=student, cycle=cycle,
        defaults={
            'application_id': f'NST-{uuid4().hex[:20].upper()}',
            'academic_year': cycle.academic_year,
            'quota': 'Continuing Students',
            'fee_category': fee_category,
            'accessibility_required': accessibility_required,
            'preferred_roommate': preferred_roommate,
            'status': 'submitted',
            'progress_percentage': 100,
            'current_step': 5,
            'room_type_preference': room_pref,
            'additional_notes': notes_combined,
            'submitted_at': now
        }
    )

    if not created:
        app.status = 'submitted'
        app.progress_percentage = 100
        app.current_step = 5
        app.room_type_preference = room_pref
        app.fee_category = fee_category
        app.accessibility_required = accessibility_required
        app.preferred_roommate = preferred_roommate
        app.additional_notes = notes_combined
        app.submitted_at = now

    if uploaded_doc:
        app.document_file = uploaded_doc
        app.document_status = 'pending'
        app.document_verified = False
        app.document_review_reason = ''

    app.save()

    from housing.services.eligibility import evaluate_application_eligibility
    is_eligible, eligibility_reasons = evaluate_application_eligibility(app, now=now, persist=True)

    ApplicationPreference.objects.filter(application=app).delete()

    saved_prefs = []
    max_ranks = max(len(ranked_hostel_names), len(ranked_room_types))
    for rank_idx in range(1, max_ranks + 1):
        h_name = ranked_hostel_names[rank_idx - 1] if rank_idx <= len(ranked_hostel_names) else None
        rt_choice = ranked_room_types[rank_idx - 1] if rank_idx <= len(ranked_room_types) else ''
        hostel = None
        if h_name:
            clean_name = str(h_name).strip()
            hostel = Hostel.objects.filter(name__iexact=clean_name, is_active=True).first()
        if hostel or rt_choice:
            ApplicationPreference.objects.create(
                application=app,
                hostel=hostel,
                room_type=rt_choice,
                rank=rank_idx
            )
            saved_prefs.append({
                'rank': rank_idx,
                'hostel': hostel.name if hostel else None,
                'room_type': rt_choice,
            })

    actor_name = request.user.get_full_name() or (student.name if student else 'Student')
    AuditLog.objects.create(
        action=f"Application {app.application_id} submitted by {student.name} ({student.student_id}) with {len(saved_prefs)} ranked preferences ({room_pref})",
        actor=actor_name
    )

    invalidate_student_caches()

    try:
        from housing.sockets import sio
        sio.emit('new_activity', {
            'action': f"New Application {app.application_id} submitted",
            'actor': student.name if student else 'Student',
            'time': 'Just now'
        })
    except Exception:
        pass

    return JsonResponse({
        'status': 'success',
        'application_id': app.application_id,
        'student_name': student.name if student else 'Student',
        'top_preference': next((pref['hostel'] for pref in saved_prefs if pref['hostel']), ''),
        'room_preference': room_pref,
        'preferences': saved_prefs,
        'is_eligible': is_eligible,
        'eligibility_reasons': eligibility_reasons,
        'message': 'Your application has been successfully saved to the database.'
    })

def _allocation_student(user):
    profile = getattr(user, 'profile', None)
    return profile.student_profile if profile and profile.role == 'student' else None


def _allocation_application(student):
    if student is None:
        return None
    applications = student.applications.select_related('cycle').order_by('-created_at', '-pk')
    return applications.filter(cycle__is_active=True).first() or applications.first()


def _published_assignment(student, application):
    if student is None or (application and application.status in ('in_progress', 'waitlisted')):
        return None, None
    assignments = AllocationRecord.objects.filter(
        student=student, run__status='published', run__approval__is_published=True,
    )
    if application:
        assignments = assignments.filter(run__cycle_id=application.cycle_id)
    else:
        assignments = assignments.filter(run__cycle__isnull=True)

    records = assignments.select_related(
        'run__cycle', 'run__approval', 'bed__room__hostel',
    ).annotate(
        published_at=Coalesce('run__approval__published_at', 'run__approval__approved_at'),
    ).order_by('-published_at', '-run_id')
    for record in records:
        letter = record.run.letters.filter(student=student).order_by('-generated_at', '-pk').first()
        if letter is None:
            # Older API publications recorded the assignment and approval but issued no letter.
            details = assignment_details(record)
            if details is None:
                continue
            approval = record.run.approval
            letter = AllocationLetter(
                student=student, run=record.run,
                **letter_values(record, application, details, approval.published_at or approval.approved_at),
            )
        return record, letter
    return None, None


@student_required
@never_cache
def status_view(request):
    student = _allocation_student(request.user)
    application = _allocation_application(student)
    assignment, letter = _published_assignment(student, application)
    preferences = []
    roommates = []
    hostel = None

    if application:
        preferences = application.preferences.select_related('hostel').all()

    if letter:
        state = 'published'
        hostel = assignment.bed.room.hostel if assignment.bed_id else Hostel.objects.filter(name=letter.hostel_name).first()
        if assignment.bed_id:
            shared_room = assignment.run.records.filter(
                bed__room_id=assignment.bed.room_id,
            ).exclude(student=student).values('student_id')
            roommates = RoommateSuggestion.objects.filter(
                target_student=student,
                suggested_student_id__in=shared_room,
                target_student__roommate_profile__consented=True,
                target_student__roommate_profile__is_active=True,
                suggested_student__roommate_profile__consented=True,
                suggested_student__roommate_profile__is_active=True,
            ).select_related('suggested_student')
    elif application is None:
        state = 'missing'
    elif application.status in ('in_progress', 'waitlisted'):
        state = application.status
    elif application.status == 'under_review' or AllocationRun.objects.filter(
        cycle_id=application.cycle_id, status__in=['draft', 'review', 'approved'],
    ).exists():
        state = 'under_review'
    else:
        state = 'submitted'

    status_context = {
        'application': application,
        'preferences': preferences,
        'letter': letter,
        'approval': assignment.run.approval if assignment else None,
        'hostel': hostel,
        'roommates': roommates,
        'state': state,
        'eligibility_status': student.eligibility_status if student else '',
        'room_change_request': student.room_change_requests.first() if letter else None,
    }
    if request.GET.get('fragment') == '1':
        return render(request, 'student/allocation_status_content.html', status_context)
    return render(request, 'student/status.html', {
        **get_base_context(request, 'status', is_admin=False),
        **status_context,
    })


def _official_letter_context(request):
    student = _allocation_student(request.user)
    _, letter = _published_assignment(student, _allocation_application(student))
    if letter is None:
        raise Http404('No published allocation letter is available.')
    return {'letter': letter, 'student': student}


@student_required
@never_cache
def student_letter_view(request):
    return render(request, 'student/allocation_letter.html', _official_letter_context(request))


@student_required
@never_cache
def student_letter_pdf_view(request):
    from django.template.loader import render_to_string

    context = _official_letter_context(request)
    letter = context['letter']
    html_string = render_to_string(
        'student/allocation_letter.html', {**context, 'is_pdf_export': True}, request=request,
    )
    try:
        from weasyprint import HTML
    except (ImportError, OSError):
        pdf_bytes = _plain_allocation_pdf(letter, context['student'])
    else:
        pdf_bytes = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf()

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{letter.letter_id}.pdf"'
    return response


def _plain_allocation_pdf(letter, student):
    """Render the published assignment on systems without WeasyPrint's native libraries."""
    lines = [
        'Official Accommodation Allocation Letter',
        f'Reference: {letter.letter_id}',
        f'Student: {student.name} ({student.student_id})',
        f'Academic cycle: {letter.academic_year or "See the student portal"}',
        f'Hostel: {letter.hostel_name}',
        f'Room {letter.room_number}, Bed {letter.bed_letter}',
        f'Room type: {letter.room_type or "Contact the housing office"}',
        f'Fee category: {letter.fee_category or "Contact the housing office"}',
        f'Move-in date: {letter.move_in_date or "To be announced"}',
        f'Issued: {timezone.localtime(letter.generated_at):%d %B %Y}',
        f'Approved by: {letter.run.approval.approved_by}',
    ]
    stream = bytearray(b'BT /F1 12 Tf 18 TL 48 740 Td\n')
    for line in lines:
        escaped = line.replace(chr(92), chr(92) * 2).replace('(', chr(92) + '(').replace(')', chr(92) + ')')
        stream.extend(f'({escaped}) Tj T*\n'.encode('cp1252', errors='replace'))
    stream.extend(b'ET')
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
        f'<< /Length {len(stream)} >>\nstream\n'.encode() + stream + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
    ]
    pdf = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, data in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f'{number} 0 obj\n'.encode() + data + b'\nendobj\n')
    xref = len(pdf)
    pdf.extend(f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode())
    for offset in offsets:
        pdf.extend(f'{offset:010} 00000 n \n'.encode())
    pdf.extend(f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(pdf)


@student_required
def hostel_change_view(request):
    student = _allocation_student(request.user)
    _, letter = _published_assignment(student, _allocation_application(student))
    if letter is None:
        return redirect('status')
    return render(request, 'student/hostel_change.html', {
        **get_base_context(request, 'hostel-change'),
        'letter': letter,
        'hostels': Hostel.objects.filter(is_active=True).order_by('name'),
        'reason_choices': RoomChangeRequest._meta.get_field('reason_category').choices,
        'requests': student.room_change_requests.all(),
    })


@student_required
@require_POST
@transaction.atomic
def submit_room_change_view(request):
    student = _allocation_student(request.user)
    _, letter = _published_assignment(student, _allocation_application(student))
    if letter is None:
        raise Http404('No published allocation is available.')
    reason_cat = request.POST.get('reason_category')
    preferred_hostel = request.POST.get('preferred_hostel', '').strip()
    details = request.POST.get('details', '').strip()
    if (
        reason_cat not in dict(RoomChangeRequest._meta.get_field('reason_category').choices)
        or not details
        or not Hostel.objects.filter(name=preferred_hostel, is_active=True).exists()
    ):
        messages.error(request, 'Choose an active hostel, select a reason, and provide details.')
        return redirect('hostel-change')

    RoomChangeRequest.objects.create(
        student=student,
        current_bed_label=f'{letter.hostel_name} · {letter.room_number}{letter.bed_letter}'[:60],
        preferred_hostel=preferred_hostel,
        reason_category=reason_cat,
        details=details,
        status='pending',
    )
    AuditLog.objects.create(
        action=f"Room change request submitted by {student.name} ({student.student_id}) for {preferred_hostel} ({reason_cat})",
        actor=request.user.get_full_name() or student.name,
    )
    invalidate_student_caches()
    messages.success(request, "Your room change request has been submitted for Warden review.")
    return redirect('status')

@student_required
def profile_view(request):
    student = _allocation_student(request.user)

    success_msg = None
    error_msg = None
    new_password = ''

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        email = request.POST.get('email', '').strip()
        phone = request.POST.get('phone')
        programme = request.POST.get('programme', '').strip()
        year = request.POST.get('year', '').strip()
        emergency_contact = request.POST.get('emergency_contact', '').strip()
        bio = request.POST.get('bio')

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
            if student:
                if name:
                    student.name = name
                    parts = name.split()
                    request.user.first_name = parts[0]
                    request.user.last_name = ' '.join(parts[1:]) if len(parts) > 1 else ''
                if email:
                    student.email = email
                    request.user.email = email
                if phone is not None:
                    student.phone = phone.strip()
                if programme:
                    student.programme = programme
                if year:
                    student.year = year
                if emergency_contact:
                    student.emergency_contact = emergency_contact
                if bio is not None:
                    student.bio = bio.strip()
                student.save()
                request.user.save()
                invalidate_student_caches()
            success_msg = 'Password updated.' if new_password else 'Profile saved.'

    return render(request, 'student/profile.html', {
        **get_base_context(request, 'student-profile'),
        'student': student,
        'success_msg': success_msg,
        'error_msg': error_msg,
        'password_form_open': bool(error_msg and new_password),
    })

# ==================== AJAX APIs ====================

def api_hostels(request):
    q = request.GET.get('q', '').lower()
    hostels = Hostel.objects.all()
    data = []
    for h in hostels:
        if q and q not in h.name.lower() and q not in h.location.lower():
            continue
        data.append({
            'name': h.name,
            'loc': h.location,
            'beds': h.beds_available,
            'price': h.price_per_semester,
            'img': h.image_url,
            'room': h.room_summary,
            'tags': h.tags,
        })
    return JsonResponse({'hostels': data})

@require_POST
def api_toggle_save_match(request, match_id):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Unauthorized'}, status=401)
    student = _allocation_student(request.user)
    if student is None:
        return JsonResponse({'error': 'Student access required'}, status=403)
    match = get_object_or_404(RoommateSuggestion, id=match_id, target_student=student)
    match.is_saved = not match.is_saved
    match.save()
    return JsonResponse({'success': True, 'is_saved': match.is_saved})
