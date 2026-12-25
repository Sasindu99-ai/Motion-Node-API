from typing import Any

from django.http import HttpRequest

from apps.accounts.models import AuditLog, User


def _extract_client_ip(request: HttpRequest | None) -> str | None:
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if isinstance(forwarded, str) and forwarded.strip():
        return forwarded.split(",")[0].strip()
    remote = request.META.get("REMOTE_ADDR")
    return remote if isinstance(remote, str) and remote.strip() else None


def record_audit_event(
    *,
    actor: User | None,
    action: str,
    target_type: str,
    target_id: str | int,
    metadata: dict[str, Any] | None = None,
    request: HttpRequest | None = None,
) -> AuditLog:
    """Create an append-only audit log entry without storing secrets."""
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        metadata=metadata or {},
        ip_address=_extract_client_ip(request),
    )
