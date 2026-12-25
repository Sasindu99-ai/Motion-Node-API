import secrets

from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services.audit import record_audit_event
from apps.devices.authentication import hash_device_secret
from apps.devices.models import Device, DeviceCredential


@transaction.atomic
def issue_device_credential(
    *,
    device: Device,
    actor: User,
    label: str = "",
    request: HttpRequest | None = None,
) -> tuple[DeviceCredential, str]:
    """Revoke any existing active credential and issue a new one-time device token."""
    now = timezone.now()
    DeviceCredential.objects.filter(device=device, revoked_at__isnull=True).update(revoked_at=now)

    key_id = f"mnk_{secrets.token_hex(8)}"
    raw_secret = secrets.token_urlsafe(32)
    credential = DeviceCredential.objects.create(
        device=device,
        key_id=key_id,
        secret_hash=hash_device_secret(raw_secret),
        label=label.strip(),
        issued_by=actor,
    )

    record_audit_event(
        actor=actor,
        action="device.credential_issued",
        target_type="device",
        target_id=device.pk,
        metadata={"key_id": key_id, "label": credential.label},
        request=request,
    )
    return credential, f"{key_id}.{raw_secret}"


@transaction.atomic
def revoke_active_credential(
    *,
    device: Device,
    actor: User,
    request: HttpRequest | None = None,
) -> bool:
    """Revoke the device's currently active credential if one exists."""
    active = DeviceCredential.objects.filter(device=device, revoked_at__isnull=True).first()
    if active is None:
        return False

    active.revoked_at = timezone.now()
    active.save(update_fields=["revoked_at"])

    record_audit_event(
        actor=actor,
        action="device.credential_revoked",
        target_type="device",
        target_id=device.pk,
        metadata={"key_id": active.key_id},
        request=request,
    )
    return True
