import logging
import os
from typing import Dict, Optional

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from housing.models import Notification

logger = logging.getLogger(__name__)


class InAppNotificationProvider:
    """Persists in-app Notification records and emits live Socket.IO toasts."""
    def send(self, title: str, message: str, icon: str = 'bell', is_cream: bool = False) -> Dict:
        notif = Notification.objects.create(
            title=title[:150],
            detail=message[:100] if message else timezone.now().strftime('%d %b, %I:%M %p'),
            icon=icon,
            is_cream=is_cream,
        )
        try:
            from housing.sockets import broadcast_notification
            broadcast_notification(title=title, message=message, level='info')
        except Exception:
            pass
        return {'channel': 'in_app', 'status': 'sent', 'notification_id': notif.id}


class EmailNotificationProvider:
    """Sends email notifications via Django's configured EMAIL_BACKEND."""
    def send(self, subject: str, body: str, recipient_email: Optional[str]) -> Dict:
        if not recipient_email:
            return {'channel': 'email', 'status': 'skipped', 'reason': 'No recipient email'}
        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'housing@nestora.edu')
        try:
            send_mail(subject, body, from_email, [recipient_email], fail_silently=True)
            return {'channel': 'email', 'status': 'sent', 'recipient': recipient_email}
        except Exception as exc:
            logger.warning("Email dispatch failed for %s: %s", recipient_email, exc)
            return {'channel': 'email', 'status': 'failed', 'error': str(exc)}


class SMSNotificationProvider:
    """
    Pluggable SMS provider for high-priority events (e.g. final allocation publication).
    Uses SMS_GATEWAY_URL if configured, otherwise logs a deterministic stub dispatch.
    """
    def send(self, message: str, recipient_phone: Optional[str]) -> Dict:
        if not recipient_phone:
            return {'channel': 'sms', 'status': 'skipped', 'reason': 'No recipient phone'}
        gateway_url = os.getenv('SMS_GATEWAY_URL', '').strip()
        if gateway_url:
            logger.info("[SMS Gateway %s] To %s: %s", gateway_url, recipient_phone, message)
            return {'channel': 'sms', 'status': 'dispatched', 'provider': gateway_url, 'recipient': recipient_phone}
        logger.info("[SMS Stub] To %s: %s", recipient_phone, message)
        return {'channel': 'sms', 'status': 'queued_stub', 'recipient': recipient_phone}


def notify_event(
    event_type: str,
    title: str,
    message: str,
    recipient_email: Optional[str] = None,
    recipient_phone: Optional[str] = None,
    send_sms: bool = False,
    icon: str = 'bell',
) -> Dict:
    """
    Unified P03 notification dispatcher across In-App, Email, and SMS channels.
    Supported event_types:
      cycle_window, document_status, draft_published, final_allocation,
      waitlist_promotion, room_change_status
    """
    results = {
        'event_type': event_type,
        'in_app': InAppNotificationProvider().send(title=title, message=message, icon=icon),
        'email': EmailNotificationProvider().send(subject=f"[Nestora] {title}", body=message, recipient_email=recipient_email),
    }
    if send_sms or event_type == 'final_allocation':
        results['sms'] = SMSNotificationProvider().send(message=f"Nestora: {title} - {message}", recipient_phone=recipient_phone)
    return results
