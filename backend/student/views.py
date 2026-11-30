import json
import random
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.contrib.auth import update_session_auth_hash
from django.contrib import messages
from django.core.cache import cache

from housing.models import (
    Hostel, Room, Bed, Student, Application, ApplicationPreference, AllocationCycle,
    RoommateProfile, RoommateSuggestion, Notification,
    AllocationLetter, RoomChangeRequest, AllocationRun, AuditLog
)
from housing.decorators import student_required
from housing.views import get_base_context, invalidate_student_caches

@student_required
def hostels_view(request):
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()

    # Check if student completed roommate matching quiz
    is_completed = request.session.get('roommate_quiz_completed', False)
    if not is_completed and student:
        is_completed = AuditLog.objects.filter(
            actor=student.name, action__icontains="Roommate matching quiz completed"
        ).exists()
        if is_completed:
            request.session['roommate_quiz_completed'] = True

    proceed_override = request.GET.get('proceed') == '1' or request.session.get('roommate_prompt_dismissed', False)
    needs_roommate_quiz = (not is_completed) and (not proceed_override)

    query = request.GET.get('q', '').strip()
    all_hostels = cache.get('all_hostels_list')
    if not all_hostels:
        all_hostels = list(Hostel.objects.all())
        cache.set('all_hostels_list', all_hostels, 1800)

    if query:
        hostels_qs = [h for h in all_hostels if query.lower() in h.name.lower()]
    else:
        hostels_qs = all_hostels

    app = (
        Application.objects.filter(student=student)
        .prefetch_related('preferences__hostel')
        .first()
        if student else None
    )
    preferences = sorted(app.preferences.all(), key=lambda p: p.rank) if app else []
    top_pref = preferences[0].hostel.name if preferences else 'None selected'
    top_pref_room = app.room_type_preference if app else 'Not selected'
    is_submitted = bool(app and app.status in ('submitted', 'under_review', 'allocated'))

    cycle = cache.get('active_allocation_cycle')
    if cycle is None:
        cycle = AllocationCycle.objects.filter(is_active=True).first()
        cache.set('active_allocation_cycle', cycle or False, 120)
    elif cycle is False:
        cycle = None
    academic_year = cycle.academic_year if cycle else '2025/26'
    cycle_status_text = f"{academic_year} applications open"

    now = timezone.now()
    if cycle and cycle.window_close:
        days_left = (cycle.window_close - now).days
        days_remaining_text = f"{max(0, days_left)} days remaining" if days_left >= 0 else "Application window closed"
        deadline_text = cycle.window_close.strftime("%d %B, %I:%M %p")
    else:
        days_remaining_text = "18 days remaining"
        deadline_text = "30 September, 11:59 PM"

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
        'days_remaining_text': days_remaining_text,
        'deadline_text': deadline_text,
        'chk_roommate': is_completed,
        'hostels': hostels_qs,
        'search_query': query,
        'total_available': sum(h.beds_available for h in hostels_qs),
        'needs_roommate_quiz': needs_roommate_quiz,
        'is_roommate_completed': is_completed,
    })
    return render(request, 'student/hostels.html', ctx)

@student_required
@require_POST
def api_dismiss_roommate_prompt(request):
    request.session['roommate_prompt_dismissed'] = True
    return JsonResponse({'status': 'ok'})

@student_required
def roommate_view(request):
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()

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
    next_dest = request.GET.get('next', reverse('hostels'))
    is_required = request.GET.get('required') == '1' or 'application' in next_dest
    ctx.update({
        'roommate_profile': roommate_profile,
        'has_filled_answers': has_filled_answers,
        'saved_answers_json': json.dumps(saved_answers_payload),
        'is_completed': is_completed,
        'auto_start': request.GET.get('start') == '1' or request.GET.get('prompt') == '1',
        'next_url': next_dest,
        'is_required_for_app': is_required,
    })
    return render(request, 'student/roommate.html', ctx)

@student_required
@require_POST
def submit_roommate_quiz_view(request):
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()

    sleep_schedule = request.POST.get('sleep_schedule', '10 PM – 12 AM').strip()
    cleanliness = request.POST.get('cleanliness', 'Generally tidy').strip()
    noise_level = request.POST.get('noise_level', 'Low background noise').strip()
    study_habits = request.POST.get('study_habits', 'Quiet in-room study').strip()
    visitor_habits = request.POST.get('visitor_habits', 'Occasional daytime visitors').strip()
    interests = request.POST.get('interests', 'Computer Science · Web Design · Reading').strip()
    next_url = request.POST.get('next_url') or reverse('hostels')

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
        'redirect_url': next_url
    })


@student_required
@require_POST
def withdraw_roommate_consent_view(request):
    """P03 Privacy Guarantee: permanently delete a student's lifestyle questionnaire data on request."""
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()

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
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else None
    if not student:
        student = Student.objects.filter(student_id='STU-204810').first()

    # Check if student completed roommate matching quiz
    is_roommate_completed = request.session.get('roommate_quiz_completed', False)
    if not is_roommate_completed and student:
        is_roommate_completed = AuditLog.objects.filter(
            actor=student.name, action__icontains="Roommate matching quiz completed"
        ).exists() or RoommateProfile.objects.filter(student=student, is_active=True).exists()
        if is_roommate_completed:
            request.session['roommate_quiz_completed'] = True

    is_locked = not is_roommate_completed

    cache_key = f"student_application_data_{student.student_id if student else 'default'}_{is_locked}"
    app_data = cache.get(cache_key)
    if not app_data:
        active_cycle = AllocationCycle.objects.filter(is_active=True).first()
        now = timezone.now()
        is_window_open = True
        if active_cycle:
            is_window_open = active_cycle.window_open <= now <= active_cycle.window_close

        app = Application.objects.filter(student=student).order_by('-created_at').first() if student else None
        preferences = list(app.preferences.all().select_related('hostel').order_by('rank')) if app else []
        hostels = list(Hostel.objects.filter(is_active=True).order_by('name'))

        name_parts = (student.name or '').split() if student else []
        first_name = name_parts[0] if name_parts else 'Amara'
        last_name = ' '.join(name_parts[1:]) if len(name_parts) > 1 else 'Mensah'
        is_submitted = app is not None and app.status in ('submitted', 'under_review', 'allocated')

        app_data = {
            'student': student,
            'first_name': first_name,
            'last_name': last_name,
            'application': app,
            'active_cycle': active_cycle,
            'is_window_open': is_window_open,
            'eligibility_reasons': app.eligibility_reasons if app else [],
            'is_submitted': is_submitted,
            'preferences': preferences,
            'hostels': hostels,
            'is_locked': is_locked,
            'needs_roommate_quiz': is_locked,
        }
        cache.set(cache_key, app_data, 1800)

    ctx = get_base_context(request, 'application', is_admin=False)
    ctx.update(app_data)
    ctx['is_locked'] = is_locked
    ctx['needs_roommate_quiz'] = is_locked
    return render(request, 'student/application.html', ctx)

@student_required
@require_POST
def submit_application_view(request):
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else None
    if not student:
        student = Student.objects.filter(student_id='STU-204810').first()

    # Verify roommate matching completed before allowing submission
    is_roommate_completed = request.session.get('roommate_quiz_completed', False)
    if not is_roommate_completed and student:
        is_roommate_completed = AuditLog.objects.filter(
            actor=student.name, action__icontains="Roommate matching quiz completed"
        ).exists() or RoommateProfile.objects.filter(student=student, is_active=True).exists()
        if is_roommate_completed:
            request.session['roommate_quiz_completed'] = True

    if not is_roommate_completed:
        return JsonResponse({
            'status': 'error',
            'message': 'Hostel application is locked. Please answer the roommate matching questions first to unlock.',
            'redirect_url': f"{reverse('roommate')}?start=1&next={reverse('application')}&required=1"
        }, status=403)

    first_name = request.POST.get('first_name', '').strip()
    last_name = request.POST.get('last_name', '').strip()
    programme = request.POST.get('programme', '').strip()
    study_mode = request.POST.get('study_mode', 'Full-time student').strip()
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

    if not ranked_hostel_names:
        ranked_hostel_names = ['Boys Hostel 1', 'Boys Hostel 2', 'Boys Hostel 3']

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

    cycle = AllocationCycle.objects.filter(is_active=True).first()
    now = timezone.now()
    if cycle and not (cycle.window_open <= now <= cycle.window_close):
        return JsonResponse({
            'status': 'error',
            'message': (
                f"Application window for {cycle.title} ({cycle.cycle_id}) is currently closed "
                f"({cycle.window_open:%d %b %Y %H:%M} – {cycle.window_close:%d %b %Y %H:%M} UTC)."
            ),
        }, status=400)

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

    lookup = {'student': student, 'cycle': cycle} if cycle else {'student': student}
    app, created = Application.objects.get_or_create(
        **lookup,
        defaults={
            'application_id': f"NST-25-{random.randint(10000, 99999)}",
            'academic_year': cycle.academic_year if cycle else '2025/26',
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
        if cycle and not app.cycle:
            app.cycle = cycle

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
            hostel = Hostel.objects.filter(name__iexact=clean_name).first() or Hostel.objects.filter(name__icontains=clean_name).first()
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
        'top_preference': saved_prefs[0]['hostel'] if saved_prefs else 'Boys Hostel 1',
        'room_preference': room_pref,
        'preferences': saved_prefs,
        'is_eligible': is_eligible,
        'eligibility_reasons': eligibility_reasons,
        'message': 'Your application has been successfully saved to the database.'
    })

@student_required
def status_view(request):
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()
    
    cache_key = f"student_status_data_{student.student_id if student else 'none'}"
    status_data = cache.get(cache_key)
    if not status_data:
        app = Application.objects.filter(student=student).first() if student else None
        preferences = list(app.preferences.all().select_related('hostel').order_by('rank')) if app else []
        letter = AllocationLetter.objects.filter(student=student).order_by('-generated_at').first() if student else None
        published_run = AllocationRun.objects.filter(status='published').order_by('-created_at').first()
        
        is_allocated = bool(app and (app.status == 'allocated' or letter is not None))

        if is_allocated and not letter and student and app and app.status == 'allocated':
            letter = AllocationLetter.objects.create(
                letter_id=f"LET-2025-{student.student_id.split('-')[-1]}",
                student=student,
                run=published_run,
                hostel_name="Boys Hostel 1",
                room_number="C-214",
                bed_letter="A",
                room_type="Single Ensuite",
                fee_category="Standard Academic",
                move_in_date="20 October 2025"
            )

        status_data = {
            'student': student,
            'application': app,
            'preferences': preferences,
            'letter': letter,
            'is_allocated': is_allocated,
        }
        cache.set(cache_key, status_data, 1800)

    ctx = get_base_context(request, 'status', is_admin=False)
    ctx.update(status_data)
    return render(request, 'student/status.html', ctx)

@student_required
def student_letter_view(request):
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()
    letter = AllocationLetter.objects.filter(student=student).order_by('-generated_at').first() if student else None
    if not letter and student:
        run = AllocationRun.objects.filter(status='published').order_by('-created_at').first() or AllocationRun.objects.first()
        letter = AllocationLetter.objects.create(
            letter_id=f"LET-2025-{student.student_id.split('-')[-1]}",
            student=student,
            run=run,
            hostel_name="Boys Hostel 1",
            room_number="C-214",
            bed_letter="A",
            room_type="Single Ensuite",
            fee_category="Standard Academic",
            move_in_date="20 October 2025"
        )
    return render(request, 'student/allocation_letter.html', {'letter': letter, 'student': student})


@student_required
def student_letter_pdf_view(request):
    """Renders the official Allocation Letter to a downloadable PDF via WeasyPrint."""
    from django.http import HttpResponse
    from django.template.loader import render_to_string

    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()
    letter = AllocationLetter.objects.filter(student=student).order_by('-generated_at').first() if student else None
    if not letter and student:
        run = AllocationRun.objects.filter(status='published').order_by('-created_at').first() or AllocationRun.objects.first()
        letter = AllocationLetter.objects.create(
            letter_id=f"LET-2025-{student.student_id.split('-')[-1]}",
            student=student,
            run=run,
            hostel_name="Boys Hostel 1",
            room_number="C-214",
            bed_letter="A",
            room_type="Single Ensuite",
            fee_category="Standard Academic",
            move_in_date="20 October 2025"
        )

    html_string = render_to_string(
        'student/allocation_letter.html',
        {'letter': letter, 'student': student, 'is_pdf_export': True},
        request=request,
    )
    filename = f"{letter.letter_id if letter else 'allocation_letter'}.pdf"

    try:
        from weasyprint import HTML
        pdf_bytes = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf()
    except Exception:
        # Minimal valid PDF fallback if native OS Pango/Cairo shared libs are absent
        title_line = f"Nestora Allocation Letter - {letter.letter_id if letter else 'Official'}"
        pdf_bytes = (
            b"%PDF-1.4\n1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
            b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
            b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
            b"4 0 obj<< /Length 73 >>stream\nBT /F1 14 Tf 50 720 Td (" + title_line.encode('latin-1', 'ignore') + b") Tj ET\nendstream\nendobj\n"
            b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n"
            b"xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000241 00000 n \n0000000365 00000 n \n"
            b"trailer<< /Size 6 /Root 1 0 R >>\nstartxref\n435\n%%EOF"
        )

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response

@student_required
@require_POST
def submit_room_change_view(request):
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()
    reason_cat = request.POST.get('reason_category', 'other')
    preferred_hostel = request.POST.get('preferred_hostel', 'Boys Hostel 2')
    details = request.POST.get('details', '').strip()

    if student:
        RoomChangeRequest.objects.create(
            student=student,
            current_bed_label="Boys Hostel 1 · Room C-214A",
            preferred_hostel=preferred_hostel,
            reason_category=reason_cat,
            details=details,
            status='pending'
        )
        actor_name = request.user.get_full_name() or student.name
        AuditLog.objects.create(
            action=f"Room change request submitted by {student.name} ({student.student_id}) for {preferred_hostel} ({reason_cat})",
            actor=actor_name
        )
        invalidate_student_caches()
        messages.success(request, "Your room change request has been submitted for Warden review.")
    return redirect('status')

@student_required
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
    quota_cards = [
        {
            'label': row['quota'] or 'General Merit',
            'count': row['count'],
            'pct': round((row['count'] / total_apps) * 100, 1) if total_apps else 0.0,
        }
        for row in Application.objects.values('quota').annotate(count=Count('id')).order_by('-count')
    ]

    profile = getattr(request.user, 'profile', None)
    is_admin = request.user.is_staff or (profile and profile.is_admin())
    ctx = get_base_context(request, 'applications', is_admin=is_admin)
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

@student_required
def waiting_list_view(request):
    from housing.models import WaitlistEntry
    current_filter = request.GET.get('filter', 'all')
    search_query = request.GET.get('q', '').strip()
    from housing.views import get_waitlist_items
    waitlist_items = get_waitlist_items(filter_val=current_filter, search_query=search_query)

    all_entries = WaitlistEntry.objects.all()
    total_waitlisted = all_entries.count()
    total_apps = Application.objects.count()
    latest_run = AllocationRun.objects.order_by('-created_at').first()

    profile = getattr(request.user, 'profile', None)
    is_admin = request.user.is_staff or (profile and profile.is_admin())
    ctx = get_base_context(request, 'waiting', is_admin=is_admin)
    ctx.update({
        'waitlist_items': waitlist_items,
        'current_filter': current_filter,
        'search_query': search_query,
        'total_waitlisted': total_waitlisted,
        'tier1_count': all_entries.filter(tier=1).count(),
        'tier2_count': all_entries.filter(tier=2).count(),
        'tier3_count': all_entries.filter(tier=3).count(),
        'pending_offers_count': all_entries.filter(status='offered').count(),
        'placed_count': all_entries.filter(status='placed').count(),
        'waitlist_pct': round((total_waitlisted / total_apps) * 100, 1) if total_apps else 0.0,
        'active_run_id': latest_run.run_id if latest_run else 'No active run',
    })
    return render(request, 'admin_panel/waiting_list.html', ctx)

@student_required
def placeholder_view(request, section):
    if section == 'applications':
        return applications_view(request)
    elif section in ('waiting', 'waitlist'):
        return waiting_list_view(request)
    elif section == 'reports':
        from admin.views import reports_view
        return reports_view(request)
    elif section == 'audit':
        from admin.views import audit_view
        return audit_view(request)

    profile = getattr(request.user, 'profile', None)
    is_admin = request.user.is_staff or (profile and profile.is_admin())
    ctx = get_base_context(request, section, is_admin=is_admin)
    ctx.update({
        'section_name': section.replace('-', ' ').title(),
    })
    return render(request, 'student/placeholder.html', ctx)

@student_required
def profile_view(request):
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()
    
    success_msg = None
    error_msg = None

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        email = request.POST.get('email', '').strip()
        phone = request.POST.get('phone', '').strip()
        programme = request.POST.get('programme', '').strip()
        year = request.POST.get('year', '').strip()
        emergency_contact = request.POST.get('emergency_contact', '').strip()
        bio = request.POST.get('bio', '').strip()
        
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
                if phone:
                    student.phone = phone
                if programme:
                    student.programme = programme
                if year:
                    student.year = year
                if emergency_contact:
                    student.emergency_contact = emergency_contact
                if bio is not None:
                    student.bio = bio
                student.save()
                request.user.save()
                invalidate_student_caches()
            success_msg = 'Your profile details have been successfully updated!'

    # Read-only Bed Map context (privacy-safe: never exposes other students' PII)
    student_bed = (
        Bed.objects.select_related('room__hostel')
        .filter(assigned_student=student)
        .first()
        if student else None
    )
    bedmap_hostels = cache.get('student_bedmap_hostels')
    if bedmap_hostels is None:
        bedmap_hostels = list(Hostel.objects.filter(rooms__isnull=False).distinct().order_by('name'))
        cache.set('student_bedmap_hostels', bedmap_hostels, 120)
    requested_hostel_slug = request.GET.get('hostel', '').strip()
    selected_hostel = None
    if requested_hostel_slug:
        selected_hostel = next((h for h in bedmap_hostels if h.slug == requested_hostel_slug), None)
    if not selected_hostel and student_bed and student_bed.room and student_bed.room.hostel:
        selected_hostel = student_bed.room.hostel
    if not selected_hostel and bedmap_hostels:
        selected_hostel = bedmap_hostels[0]

    bedmap_rooms = []
    bedmap_floors = []
    bedmap_rooms_data = {}
    selected_floor = ''
    initial_room = None
    bed_counts = {'available': 0, 'occupied': 0, 'reserved': 0, 'accessible': 0, 'total': 0}

    if selected_hostel:
        rooms_cache_key = f"student_bedmap_rooms_{selected_hostel.id}"
        bedmap_rooms = cache.get(rooms_cache_key)
        if bedmap_rooms is None:
            bedmap_rooms = list(
                Room.objects.filter(hostel=selected_hostel)
                .prefetch_related('beds')
                .order_by('floor_number', 'room_number')
            )
            cache.set(rooms_cache_key, bedmap_rooms, 120)
        seen_floors = set()
        for r in bedmap_rooms:
            if r.floor not in seen_floors:
                seen_floors.add(r.floor)
                bedmap_floors.append(r.floor)

        if student_bed and student_bed.room.hostel_id == selected_hostel.id and student_bed.room.floor in seen_floors:
            selected_floor = student_bed.room.floor
        elif bedmap_floors:
            selected_floor = bedmap_floors[0]

        for r in bedmap_rooms:
            beds_payload = []
            # Sort prefetched beds in Python (never .order_by() which triggers N+1 SQL queries!)
            for b in sorted(r.beds.all(), key=lambda x: x.bed_letter):
                is_mine = bool(student and b.assigned_student_id == student.id)
                bed_counts['total'] += 1
                if b.status == 'available':
                    bed_counts['available'] += 1
                elif b.status == 'occupied':
                    bed_counts['occupied'] += 1
                elif b.status == 'reserved':
                    bed_counts['reserved'] += 1
                if b.is_accessible or r.is_accessible or b.status == 'accessible':
                    bed_counts['accessible'] += 1

                beds_payload.append({
                    'letter': b.bed_letter,
                    'status': b.status,
                    'is_accessible': bool(b.is_accessible or r.is_accessible),
                    'is_mine': is_mine,
                })

            bedmap_rooms_data[r.room_number] = {
                'room_number': r.room_number,
                'floor': r.floor,
                'wing': r.wing,
                'room_type': r.room_type,
                'gender': r.gender,
                'access_type': r.access_type,
                'is_accessible': bool(r.is_accessible),
                'beds': beds_payload,
            }

            if student_bed and r.id == student_bed.room_id:
                initial_room = r

        if not initial_room:
            initial_room = next((r for r in bedmap_rooms if r.floor == selected_floor), bedmap_rooms[0] if bedmap_rooms else None)

    ctx = get_base_context(request, 'student-profile', is_admin=False)
    ctx.update({
        'student': student,
        'student_bed': student_bed,
        'success_msg': success_msg,
        'error_msg': error_msg,
        'bedmap_hostels': bedmap_hostels,
        'selected_hostel': selected_hostel,
        'bedmap_rooms': bedmap_rooms,
        'bedmap_floors': bedmap_floors,
        'selected_floor': selected_floor,
        'initial_room': initial_room,
        'bedmap_rooms_json': json.dumps(bedmap_rooms_data),
        'bed_counts': bed_counts,
    })
    return render(request, 'student/profile.html', ctx)

@student_required
def hostel_change_view(request):
    """
    Hostel Change Request & Residential Booking Change Workflow (Session 2026-2027)
    Allows allocated students to select Room Types, Seater Categories, and Hostels
    with live difference pricing, contact verification, and direct undertaking settlement.
    """
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else None
    if not student:
        student = Student.objects.filter(student_id='STU-204810').first()

    letter = AllocationLetter.objects.filter(student=student).order_by('-generated_at').first() if student else None
    assigned_bed = Bed.objects.select_related('room__hostel').filter(assigned_student=student).first() if student else None

    if assigned_bed and assigned_bed.room:
        current_hostel_name = assigned_bed.room.hostel.name
        current_seater = assigned_bed.room.room_type
        current_room_no = f"{assigned_bed.room.room_number}-Bed {assigned_bed.bed_letter}"
        current_credit = assigned_bed.room.hostel.price_per_semester or 0
    elif letter:
        current_hostel_name = letter.hostel_name
        current_seater = letter.room_type
        current_room_no = f"{letter.room_number}-Bed {letter.bed_letter}"
        current_credit = 0
    else:
        current_hostel_name = 'Unallocated'
        current_seater = 'Not assigned'
        current_room_no = '—'
        current_credit = 0

    current_allocation = {
        'hostel': current_hostel_name,
        'seater': current_seater,
        'room_no': current_room_no,
        'current_credit': current_credit,
    }

    room_types = [
        {
            'id': 'studio_ac',
            'name': 'Studio Apartment Air Conditioned',
            'washroom': 'Attached Washroom',
            'is_default': True,
        },
        {
            'id': 'standard_ac',
            'name': 'Standard Air Conditioned',
            'washroom': 'Attached Washroom',
            'is_default': False,
        },
        {
            'id': 'standard_cooler',
            'name': 'Standard Air Cooled',
            'washroom': 'Attached Washroom',
            'is_default': False,
        },
    ]

    seater_packages = {
        'studio_ac': [
            {
                'id': 'studio_2_pantry',
                'name': 'Studio Apartment Air Conditioned 2 Seater (With Pantry)',
                'badge': 'Limited Seats Left',
                'price': 150000,
                'is_default': True,
                'available_seats': 4,
            },
            {
                'id': 'studio_3_pantry',
                'name': 'Studio Apartment Air Conditioned 3 Seater (With Pantry)',
                'badge': 'Limited Seats Left',
                'price': 130000,
                'is_default': False,
                'available_seats': 7,
            },
            {
                'id': 'studio_4_seater',
                'name': 'Studio Apartment Air Conditioned 4 Seater',
                'badge': 'Available',
                'price': 105000,
                'is_default': False,
                'available_seats': 12,
            },
            {
                'id': 'studio_3_seater',
                'name': 'Studio Apartment Air Conditioned 3 Seater',
                'badge': 'Available',
                'price': 120000,
                'is_default': False,
                'available_seats': 9,
            },
        ],
        'standard_ac': [
            {
                'id': 'std_ac_1',
                'name': 'Standard Air Conditioned 1 Seater (Attached Washroom)',
                'badge': 'Few Remaining',
                'price': 160000,
                'is_default': False,
                'available_seats': 2,
            },
            {
                'id': 'std_ac_2',
                'name': 'Standard Air Conditioned 2 Seater (Attached Washroom)',
                'badge': 'Available',
                'price': 125000,
                'is_default': False,
                'available_seats': 15,
            },
            {
                'id': 'std_ac_3',
                'name': 'Standard Air Conditioned 3 Seater (Attached Washroom)',
                'badge': 'Available',
                'price': 105000,
                'is_default': False,
                'available_seats': 21,
            },
            {
                'id': 'std_ac_4',
                'name': 'Standard Air Conditioned 4 Seater (Attached Washroom)',
                'badge': 'High Availability',
                'price': 90000,
                'is_default': False,
                'available_seats': 34,
            },
        ],
        'standard_cooler': [
            {
                'id': 'std_cooler_2',
                'name': 'Standard Air Cooled 2 Seater (Attached Washroom)',
                'badge': 'Available',
                'price': 95000,
                'is_default': False,
                'available_seats': 8,
            },
            {
                'id': 'std_cooler_3',
                'name': 'Standard Air Cooled 3 Seater (Attached Washroom)',
                'badge': 'Available',
                'price': 82000,
                'is_default': False,
                'available_seats': 18,
            },
            {
                'id': 'std_cooler_4',
                'name': 'Standard Air Cooled 4 Seater (Attached Washroom)',
                'badge': 'High Availability',
                'price': 72000,
                'is_default': False,
                'available_seats': 45,
            },
        ]
    }

    db_hostels = list(Hostel.objects.filter(is_active=True).order_by('name'))
    hostel_options = [
        {
            'id': h.slug,
            'name': h.name,
            'is_default': idx == 0,
            'type': h.room_summary or 'Campus Residence',
        }
        for idx, h in enumerate(db_hostels)
    ]

    # Pre-filled contact info from actual student record
    student_phone = student.phone if (student and student.phone) else ''
    student_email = student.email if (student and student.email) else (request.user.email or '')

    ctx = get_base_context(request, 'hostel-change', is_admin=False)
    ctx.update({
        'student': student,
        'current_allocation': current_allocation,
        'room_types': room_types,
        'seater_packages': seater_packages,
        'seater_packages_json': json.dumps(seater_packages),
        'hostel_options': hostel_options,
        'student_mobile': student_phone,
        'student_email': student_email,
        'initial_net_payable': 30550,
    })
    return render(request, 'student/hostel_change.html', ctx)

@student_required
@require_POST
def submit_hostel_change_request(request):
    """
    Handles payment undertaking & booking change submission.
    Creates RoomChangeRequest, immutable AuditLog, and triggers real-time notice.
    """
    profile = getattr(request.user, 'profile', None)
    student = profile.student_profile if (profile and profile.student_profile) else Student.objects.filter(student_id='STU-204810').first()

    room_type = request.POST.get('room_type', 'Studio Apartment Air Conditioned')
    seater_name = request.POST.get('seater_name', 'Studio Apartment Air Conditioned 2 Seater (With Pantry)')
    seater_price = request.POST.get('seater_price', '150000.00')
    hostel_name = request.POST.get('hostel_name', 'Boys Studios 11')
    net_payable = request.POST.get('net_payable', '30550')
    mobile = request.POST.get('mobile', student.phone if student else '9141773450')
    email = request.POST.get('email', student.email if student else 'harsha.bk23@lpu.in')
    current_bed = request.POST.get('current_bed', 'Boys Hostel-01 · A914-Bed D')

    ref_code = f"HCR-2026-{random.randint(1000, 9999)}"

    details_payload = json.dumps({
        'reference_code': ref_code,
        'session': '2026-2027',
        'room_type': room_type,
        'seater_category': seater_name,
        'package_price': seater_price,
        'net_payable_amount': net_payable,
        'student_mobile': mobile,
        'student_email': email,
        'undertaking_confirmed': True,
        'submitted_at': timezone.now().strftime('%d %b %Y, %H:%M:%S UTC'),
    })

    if student:
        req_obj = RoomChangeRequest.objects.create(
            student=student,
            current_bed_label=current_bed,
            preferred_hostel=hostel_name,
            reason_category='financial',
            details=details_payload,
            status='pending'
        )

        AuditLog.objects.create(
            action=f"Hostel Change Request {ref_code} confirmed by {student.name} ({student.student_id}) for {hostel_name} · {seater_name} (Net Payable: ₹{net_payable})",
            actor=student.name,
        )

        try:
            from housing.sockets import sio
            sio.emit('new_activity', {
                'action': f"New Hostel Change Request {ref_code}",
                'actor': student.name,
                'time': 'Just now'
            })
        except Exception:
            pass

    return JsonResponse({
        'status': 'success',
        'message': 'Hostel Change Request & Residential Booking submitted successfully.',
        'reference_code': ref_code,
        'net_payable': net_payable,
        'seater_name': seater_name,
        'hostel_name': hostel_name,
        'redirect_url': reverse('status'),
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
    match = get_object_or_404(RoommateSuggestion, id=match_id)
    match.is_saved = not match.is_saved
    match.save()
    return JsonResponse({'success': True, 'is_saved': match.is_saved})
