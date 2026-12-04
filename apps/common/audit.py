import logging

from django.utils import timezone

logger = logging.getLogger("apps.audit")


def write_audit(user, action, entity_name, entity_id, details=None, tenant_id=None, inst_id=None):
    """Insert a row into audit_logs. Never breaks the main operation."""
    from apps.administration.models import AuditLog

    try:
        AuditLog.objects.create(
            tenant_id=tenant_id if tenant_id is not None else getattr(user, "tenant_id", None),
            inst_id=inst_id if inst_id is not None else (getattr(user, "branch_id", None) or None),
            user_id=user.user_id,
            action=action,
            entity_name=entity_name,
            entity_id=str(entity_id),
            details=None if details is None else str(details)[:1000],
            created_at=timezone.now(),
        )
    except Exception:  # pragma: no cover - auditing must not fail the business transaction
        logger.exception("Failed to write audit log %s %s %s", action, entity_name, entity_id)
