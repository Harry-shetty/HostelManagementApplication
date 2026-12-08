from django.shortcuts import render, redirect
from django.shortcuts import get_object_or_404
from django.http import FileResponse, Http404
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_safe
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib import messages
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
import random

from .models import (
    Application, Student, Notification, UserProfile, AuditLog
)
from .decorators import _get_user_role

DEMO_ACCOUNTS = {
    'admin': ('admin123', ('chief_warden', 'admin')),
    'warden': ('warden123', ('warden',)),
    'student': ('student123', ('student',)),
}

def invalidate_allocation_caches():
    cache.clear()

def invalidate_student_caches():
    cache.clear()

def get_base_context(request, active_view='overview', is_admin=False):
    notifications = cache.get('recent_notifications')
    if notifications is None:
        notifications = list(Notification.objects.all()[:5])
        cache.set('recent_notifications', notifications, 1800)
    unread_count = len(notifications)

    current_user = request.user if (request.user and request.user.is_authenticated) else None
    user_is_admin = False
    display_name = 'Dr. Sarah Moore' if is_admin else 'Amara Mensah'
    display_role = 'Head Warden' if is_admin else 'Student Portal'
    avatar = 'SM' if is_admin else 'AM'
    profile = None
    student_obj = None

    if current_user:
        # Cache user metadata in session to avoid database queries on every page hit
        session_meta = getattr(request, 'session', {}).get('user_meta') if hasattr(request, 'session') else None
        if not session_meta or session_meta.get('user_id') != current_user.id:
            profile = getattr(current_user, 'profile', None)
            user_is_admin = current_user.is_staff or current_user.is_superuser or (profile and profile.is_admin())
            if user_is_admin:
                full_name = f"{current_user.first_name} {current_user.last_name}".strip()
                display_name = full_name if full_name else (profile.title if profile and profile.title else 'Dr. Sarah Moore')
                display_role = profile.title if (profile and profile.title) else 'Head Warden'
                clean_parts = [p for p in display_name.replace('Dr.', '').strip().split() if p]
                avatar = ''.join(p[0].upper() for p in clean_parts[:2]) if clean_parts else 'SM'
            else:
                student_obj = profile.student_profile if profile and profile.student_profile else Student.objects.filter(student_id='STU-204810').first()
                display_name = student_obj.name if student_obj else (current_user.username or 'Amara Mensah')
                display_role = f"{student_obj.programme} · {student_obj.year}" if student_obj else 'Student Portal'
                avatar = student_obj.avatar_initials if student_obj and student_obj.avatar_initials else 'AM'

            if hasattr(request, 'session'):
                request.session['user_meta'] = {
                    'user_id': current_user.id,
                    'user_is_admin': user_is_admin,
                    'display_name': display_name,
                    'display_role': display_role,
                    'avatar': avatar,
                }
        else:
            user_is_admin = session_meta['user_is_admin']
            display_name = session_meta['display_name']
            display_role = session_meta['display_role']
            avatar = session_meta['avatar']

    return {
        'active_view': active_view,
        'is_admin': is_admin,
        'user_is_admin': user_is_admin,
        'current_user': current_user,
        'workspace_role': ('sys_admin' if current_user.is_superuser else _get_user_role(current_user)) if current_user else '',
        'profile': profile,
        'student_obj': student_obj,
        'unread_count': unread_count,
        'admin_name': display_name if user_is_admin else 'Dr. Sarah Moore',
        'admin_role': display_role if user_is_admin else 'Head Warden',
        'student_name': display_name if not user_is_admin else 'Amara Mensah',
        'student_meta': display_role if not user_is_admin else 'Computer Science · Year 2',
        'avatar': avatar,
    }

def login_view(request):
    next_url = request.GET.get('next', '')
    if not url_has_allowed_host_and_scheme(next_url, {request.get_host()}, require_https=request.is_secure()):
        next_url = ''
    
    if request.user.is_authenticated:
        profile = getattr(request.user, 'profile', None)
        if request.user.is_staff or (profile and profile.is_admin()):
            return redirect(next_url or 'admin-overview')
        return redirect(next_url or 'hostels')

    error = None
    if request.method == 'POST':
        demo_account = request.POST.get('demo_account')
        if demo_account is not None:
            if not settings.DEMO_QUICK_LOGIN or demo_account not in DEMO_ACCOUNTS:
                raise Http404
            username = demo_account
            password, allowed_roles = DEMO_ACCOUNTS[demo_account]
            next_target = ''
        else:
            username = request.POST.get('username', '').strip()
            password = request.POST.get('password', '').strip()
            next_target = request.POST.get('next', '')
            if not url_has_allowed_host_and_scheme(next_target, {request.get_host()}, require_https=request.is_secure()):
                next_target = ''

            # Support logging in with the student's university ID.
            student_user = Student.objects.filter(student_id=username).first()
            if student_user and hasattr(student_user, 'user_profile'):
                username = student_user.user_profile.user.username

        user = authenticate(request, username=username, password=password)
        if user is not None and demo_account is not None:
            profile = getattr(user, 'profile', None)
            if (
                profile is None or profile.role not in allowed_roles
                or (demo_account == 'warden' and (user.is_superuser or not profile.assigned_hostel_id))
                or (demo_account == 'student' and (user.is_staff or user.is_superuser or not profile.student_profile_id))
            ):
                user = None
        if user is not None:
            login(request, user)
            profile = getattr(user, 'profile', None)
            is_admin = user.is_staff or user.is_superuser or (profile and profile.is_admin())
            
            if next_target:
                return redirect(next_target)
            return redirect('admin-overview' if is_admin else 'hostels')
        else:
            error = (
                'This demo account is unavailable. Sign in with your username and password.'
                if demo_account is not None else
                'Invalid credentials. Please verify your username and password.'
            )

    return render(request, 'housing/login.html', {
        'error': error,
        'next_url': next_url,
        'demo_quick_login': settings.DEMO_QUICK_LOGIN,
    })

def logout_view(request):
    logout(request)
    return redirect('login')


@require_safe
def application_document(request, application_id):
    if not request.user.is_authenticated:
        raise Http404
    documents = Application.objects.exclude(document_file='')
    if not request.user.is_superuser and _get_user_role(request.user) not in (
        'hostel_admin', 'chief_warden', 'sys_admin', 'admin',
    ):
        documents = documents.filter(student__user_profile__user=request.user)
    application = get_object_or_404(documents, pk=application_id)
    if not application.document_file:
        raise Http404
    try:
        file = application.document_file.open('rb')
    except FileNotFoundError as error:
        raise Http404 from error
    return FileResponse(file, as_attachment=True)

def signup_view(request):
    if request.user.is_authenticated:
        profile = getattr(request.user, 'profile', None)
        if request.user.is_staff or (profile and profile.is_admin()):
            return redirect('admin-overview')
        return redirect('hostels')

    error = None
    form_data = {
        'name': '',
        'student_id': '',
        'email': '',
        'username': '',
        'programme': 'Computer Science',
        'year': 'Year 1',
        'phone': '',
    }

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        student_id = request.POST.get('student_id', '').strip().upper()
        email = request.POST.get('email', '').strip().lower()
        username = request.POST.get('username', '').strip().lower()
        programme = request.POST.get('programme', '').strip() or 'Computer Science'
        year = request.POST.get('year', '').strip() or 'Year 1'
        phone = request.POST.get('phone', '').strip()
        password = request.POST.get('password', '').strip()
        confirm_password = request.POST.get('confirm_password', '').strip()

        form_data.update({
            'name': name,
            'student_id': student_id,
            'email': email,
            'username': username,
            'programme': programme,
            'year': year,
            'phone': phone,
        })

        # Generate username from student ID or email if omitted
        if not username:
            if student_id:
                username = student_id.lower().replace('-', '')
            elif email:
                username = email.split('@')[0]
            else:
                username = name.lower().replace(' ', '')

        # Validations
        if not name or not student_id or not email or not password:
            error = 'Please fill out all required fields.'
        elif len(password) < 6:
            error = 'Password must be at least 6 characters long.'
        elif password != confirm_password:
            error = 'Passwords do not match. Please re-enter.'
        elif User.objects.filter(username__iexact=username).exists():
            error = f"Username '{username}' is already taken. Please choose another."
        elif User.objects.filter(email__iexact=email).exists():
            error = f"An account with email '{email}' already exists."
        elif Student.objects.filter(student_id__iexact=student_id).exists():
            error = f"Student ID '{student_id}' is already registered in the housing system."
        else:
            try:
                with transaction.atomic():
                    name_parts = name.split()
                    first_name = name_parts[0]
                    last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else ""

                    user = User.objects.create_user(
                        username=username,
                        email=email,
                        password=password,
                        first_name=first_name,
                        last_name=last_name
                    )

                    colors = ['green', 'forest', 'teal', 'emerald', 'blue']
                    chosen_color = random.choice(colors)

                    student = Student.objects.create(
                        name=name,
                        student_id=student_id,
                        email=email,
                        programme=programme,
                        year=year,
                        avatar_color=chosen_color,
                        phone=phone or '+91 98765 43210',
                        eligibility_status='Verified'
                    )

                    UserProfile.objects.create(
                        user=user,
                        role='student',
                        student_profile=student,
                        title='Student'
                    )

                    invalidate_student_caches()

                    AuditLog.objects.create(
                        action=f"New student self-registered: {name} ({student_id})",
                        actor=name
                    )

                    # Real-time live sync notification to Warden dashboard
                    try:
                        from housing.sockets import broadcast_notification, sio
                        broadcast_notification(
                            title="New Student Registered",
                            message=f"{name} ({student_id}) registered in {programme}",
                            level="info",
                            target_role="admin"
                        )
                        sio.emit('new_activity', {
                            'actor': name,
                            'action': f"Registered as student ({student_id})",
                            'time': "Just now"
                        })
                    except Exception:
                        pass

                    login(request, user, backend='housing.auth_backend.CachedModelBackend')
                    messages.success(request, f"Welcome to Nestora, {name}! Your student housing account is ready.")
                    return redirect('hostels')
            except Exception as e:
                error = f"Could not create account: {str(e)}"

    return render(request, 'housing/signup.html', {
        'error': error,
        'form_data': form_data,
    })


def get_applications_list(filter_val=None, search_query=None):
    from housing.models import Application
    items = []
    apps = (
        Application.objects.select_related('student', 'cycle')
        .prefetch_related('preferences__hostel')
        .all()
        .order_by('-submitted_at')
    )
    for app in apps:
        s = app.student
        prefs = sorted(app.preferences.all(), key=lambda p: p.rank)
        first_pref = prefs[0].hostel.name if len(prefs) > 0 else '—'
        second_pref = prefs[1].hostel.name if len(prefs) > 1 else '—'
        status_display_map = {
            'under_review': 'Under Review',
            'submitted': 'Under Review' if s.eligibility_status != 'Verified' else 'Verified',
            'allocated': 'Allocated',
            'waitlisted': 'Waitlisted',
            'in_progress': 'In Progress'
        }
        status_str = status_display_map.get(app.status, 'Verified')
        if s.eligibility_status == 'Review':
            status_str = 'Under Review'

        items.append({
            'id': app.application_id,
            'student_name': s.name,
            'student_id': s.student_id,
            'programme': f"{s.programme} · {s.year}",
            'first_preference': first_pref,
            'second_preference': second_pref,
            'room_type': app.room_type_preference,
            'quota': app.quota,
            'status': status_str,
            'submitted_at': app.submitted_at.strftime('%d %b %Y, %H:%M') if app.submitted_at else 'Recently',
            'avatar_initials': s.avatar_initials,
            'avatar_color': s.avatar_color,
            'notes': app.additional_notes
        })

    if filter_val == 'under_review':
        items = [i for i in items if i['status'] in ('Under Review', 'Action Required')]
    elif filter_val == 'verified':
        items = [i for i in items if i['status'] in ('Verified', 'Allocated')]
    elif filter_val == 'special':
        items = [i for i in items if i['quota'] == 'Special Accommodations']

    if search_query:
        sq = search_query.lower()
        items = [
            i for i in items if (
                sq in i['student_name'].lower() or
                sq in i['student_id'].lower() or
                sq in i['id'].lower() or
                sq in i['programme'].lower()
            )
        ]
    return items


def get_waitlist_items(filter_val=None, search_query=None, entries=None):
    from housing.models import WaitlistEntry
    from django.utils import timezone
    items = []
    if entries is None:
        entries = WaitlistEntry.objects.all()
    entries = entries.select_related('student', 'cycle').order_by('position')
    now = timezone.now()
    for entry in entries:
        s = entry.student
        exp_str = None
        if entry.status == 'offered' and entry.offer_expires_at:
            hrs = int((entry.offer_expires_at - now).total_seconds() // 3600)
            bed = f" ({entry.offer_bed_label})" if entry.offer_bed_label else ""
            exp_str = f"Expires in {hrs}h{bed}" if hrs > 0 else "Offer Expired"

        status_label = entry.get_status_display()
        if entry.status == 'active':
            status_label = f"Queued (#{entry.position})" if entry.position > 3 else "Next in Line"

        items.append({
            'position': entry.position,
            'student_name': s.name,
            'student_id': s.student_id,
            'programme': f"{s.programme} · {s.year}",
            'tier': entry.tier_label,
            'preferred_hostel': entry.preferred_hostels,
            'room_type': entry.room_type_preference,
            'date_queued': entry.queued_at.strftime('%d %b %Y'),
            'status': status_label,
            'expiration': exp_str,
            'avatar_initials': s.avatar_initials,
            'avatar_color': s.avatar_color
        })

    if filter_val == 'tier1':
        items = [i for i in items if 'Tier 1' in i['tier']]
    elif filter_val == 'pending':
        items = [i for i in items if i['status'] == 'Offer Pending']
    elif filter_val == 'placed':
        items = [i for i in items if i['status'] == 'Promoted & Allocated']

    if search_query:
        sq = search_query.lower()
        items = [
            i for i in items if (
                sq in i['student_name'].lower() or
                sq in i['student_id'].lower() or
                sq in str(i['position']) or
                sq in i['programme'].lower()
            )
        ]
    return items
