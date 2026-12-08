from typing import List, Tuple
from django.utils import timezone
from housing.models import EligibilityRule


def _check_rule(rule: EligibilityRule, application, now) -> Tuple[bool, str]:
    """
    Evaluate a single EligibilityRule against an Application instance.
    Returns (passed: bool, reason: str).
    """
    cond = rule.condition_json or {}
    student = application.student
    default_msg = rule.failure_message or f"[{rule.code}] {rule.name}: {rule.description}"

    if rule.rule_type == 'enrolment_status':
        allowed = cond.get('allowed_statuses')
        excluded = cond.get('excluded_statuses', [])
        status_val = getattr(student, 'eligibility_status', '') if student else ''
        if allowed and status_val not in allowed:
            return False, default_msg
        if excluded and status_val in excluded:
            return False, default_msg
        return True, ''

    if rule.rule_type == 'fee_category':
        allowed = cond.get('allowed_categories')
        excluded = cond.get('excluded_categories', [])
        fee_val = getattr(application, 'fee_category', '') or ''
        if allowed and fee_val not in allowed:
            return False, default_msg
        if excluded and fee_val in excluded:
            return False, default_msg
        return True, ''

    if rule.rule_type == 'programme_condition':
        allowed_progs = cond.get('allowed_programmes')
        excluded_progs = cond.get('excluded_programmes', [])
        allowed_years = cond.get('allowed_years')
        prog_val = (getattr(student, 'programme', '') or '').lower() if student else ''
        year_val = getattr(student, 'year', '') if student else ''
        if allowed_progs and not any(p.lower() in prog_val for p in allowed_progs):
            return False, default_msg
        if excluded_progs and any(p.lower() in prog_val for p in excluded_progs):
            return False, default_msg
        if allowed_years and year_val not in allowed_years:
            return False, default_msg
        return True, ''

    if rule.rule_type == 'document_verification':
        require_verified = cond.get('require_verified', True)
        require_upload = cond.get('require_upload', False)
        if getattr(application, 'document_status', '') == 'rejected':
            rej_reason = getattr(application, 'document_review_reason', '') or default_msg
            return False, f"Document rejected: {rej_reason}"
        if require_upload and not getattr(application, 'document_file', None):
            return False, default_msg
        if require_verified and not getattr(application, 'document_verified', False):
            return False, default_msg
        return True, ''

    if rule.rule_type == 'cycle_window':
        cycle = getattr(application, 'cycle', None)
        if not cycle:
            return False, default_msg
        submitted_at = application.submitted_at or now
        if not (cycle.window_open <= submitted_at <= cycle.window_close):
            return False, (
                rule.failure_message
                or f"Application cycle {cycle.cycle_id} is closed (window: {cycle.window_open:%d %b %Y} – {cycle.window_close:%d %b %Y})."
            )
        return True, ''

    # Custom rule fallback: optional simple field/value matching
    field_name = cond.get('field')
    allowed_values = cond.get('allowed_values')
    if field_name and allowed_values is not None:
        val = getattr(application, field_name, None)
        if val is None and student is not None:
            val = getattr(student, field_name, None)
        if val not in allowed_values:
            return False, default_msg

    return True, ''


def evaluate_application_eligibility(application, now=None, persist: bool = True) -> Tuple[bool, List[str]]:
    """
    Evaluate all active EligibilityRules against an Application.
    Returns (is_eligible: bool, reasons: list[str]) and optionally persists
    reasons onto application.eligibility_reasons.
    """
    now = now or timezone.now()
    active_rules = EligibilityRule.objects.filter(is_active=True).order_by('id')

    reasons: List[str] = []
    is_eligible = True

    for rule in active_rules:
        passed, reason = _check_rule(rule, application, now)
        if not passed:
            reasons.append(reason)
            if rule.is_mandatory:
                is_eligible = False

    if persist and application.pk:
        application.eligibility_reasons = reasons
        application.save(update_fields=['eligibility_reasons'])

    return is_eligible, reasons
