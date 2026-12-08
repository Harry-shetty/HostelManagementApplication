from functools import wraps
from django.shortcuts import redirect, render
from django.urls import reverse

READ_ONLY_METHODS = ('GET', 'HEAD', 'OPTIONS')


def _get_user_role(user):
    profile = getattr(user, 'profile', None)
    if profile and profile.role:
        return profile.role
    if user.is_superuser:
        return 'sys_admin'
    if user.is_staff:
        return 'chief_warden'
    return 'student'


def role_required(*allowed_roles, read_only_roles=(), required_label=None):
    """
    Generic RBAC decorator enforcing P03's 6-role permission matrix.
    - Superusers are always allowed.
    - Users in `read_only_roles` (e.g. `dean`) can access GET/HEAD/OPTIONS
      but receive 403 Forbidden on mutating HTTP methods.
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect(f"{reverse('login')}?next={request.path}")

            if request.user.is_superuser:
                return view_func(request, *args, **kwargs)

            role = _get_user_role(request.user)
            permitted = set(allowed_roles) | set(read_only_roles)

            if role not in permitted:
                return render(request, 'housing/access_denied.html', {
                    'required_role': required_label or ', '.join(allowed_roles),
                    'current_user': request.user,
                }, status=403)

            if role in read_only_roles and role not in allowed_roles and request.method not in READ_ONLY_METHODS:
                return render(request, 'housing/access_denied.html', {
                    'required_role': required_label or 'Write-Authorized Administrator',
                    'current_user': request.user,
                }, status=403)

            return view_func(request, *args, **kwargs)
        return _wrapped_view
    return decorator


def student_required(view_func):
    """Require an authenticated account linked to its student record."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"{reverse('login')}?next={request.path}")
        profile = getattr(request.user, 'profile', None)
        if profile is None or profile.role != 'student' or not profile.student_profile_id:
            return render(request, 'housing/access_denied.html', {
                'required_role': 'Student', 'current_user': request.user,
            }, status=403)
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def admin_required(view_func):
    """
    Backward-compatible admin workspace guard:
    - Grants full access to warden, chief_warden, hostel_admin, sys_admin (and legacy 'admin').
    - Grants read-only access (GET/HEAD/OPTIONS) to dean, blocking mutations with 403.
    - Blocks students with 403.
    """
    return role_required(
        'warden', 'chief_warden', 'hostel_admin', 'sys_admin', 'admin',
        read_only_roles=('dean',),
        required_label='Warden Admin',
    )(view_func)


def warden_required(view_func):
    """Warden, Chief Warden, or System Administrator."""
    return role_required(
        'warden', 'chief_warden', 'sys_admin', 'admin',
        required_label='Warden',
    )(view_func)


def chief_warden_required(view_func):
    """Chief Warden or System Administrator (cross-hostel approvals & publish all)."""
    return role_required(
        'chief_warden', 'sys_admin', 'admin',
        required_label='Chief Warden',
    )(view_func)


def hostel_admin_required(view_func):
    """Hostel Administrator, Chief Warden, or System Administrator (inventory, cycles, quotas)."""
    return role_required(
        'hostel_admin', 'chief_warden', 'sys_admin', 'admin',
        required_label='Hostel Administrator',
    )(view_func)


def dean_or_admin_required(view_func):
    """Read-only analytics access for Dean of Student Welfare; full access for admin roles."""
    return role_required(
        'warden', 'chief_warden', 'hostel_admin', 'sys_admin', 'admin',
        read_only_roles=('dean',),
        required_label='Dean of Student Welfare / Admin',
    )(view_func)


def sys_admin_required(view_func):
    """System Administrator only (allocation weights, system config, user administration)."""
    return role_required(
        'sys_admin',
        required_label='System Administrator',
    )(view_func)
