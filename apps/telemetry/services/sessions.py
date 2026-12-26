from datetime import datetime
from typing import Any
from uuid import UUID

from django.db import transaction
from django.http import Http404, HttpRequest
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied

from apps.accounts.models import User, UserRole
from apps.accounts.services.audit import record_audit_event
from apps.devices.models import AcquisitionState, Device, DeviceStatus
from apps.telemetry.models import RecordingSession, SessionState
from apps.telemetry.services.authorization import can_archive_session, scope_sessions_for_user


class SessionConflictError(APIException):
    status_code = 409
    default_detail = "Session conflict."
    default_code = "session_conflict"


@transaction.atomic
def start_or_reconcile_device_session(
    *,
    device: Device,
    session_id: UUID,
    started_at_utc: datetime | None = None,
    started_monotonic_us: int | None = None,
    title: str = "",
    firmware_version: str = "",
    metadata: dict[str, Any] | None = None,
) -> tuple[RecordingSession, bool]:
    """Create a device recording session or reconcile an existing UUID owned by the same device."""
    session = RecordingSession.objects.select_for_update().filter(pk=session_id).first()
    created = False

    if session is not None:
        if session.device_id != device.pk:
            raise PermissionDenied("Session belongs to another device.")
        if session.is_archived:
            raise SessionConflictError("Cannot start or reconcile an archived session.")

        update_fields: list[str] = []
        if started_at_utc is not None and session.started_at_utc is None:
            session.started_at_utc = started_at_utc
            update_fields.append("started_at_utc")
        if started_monotonic_us is not None and session.started_monotonic_us is None:
            session.started_monotonic_us = started_monotonic_us
            update_fields.append("started_monotonic_us")
        if title.strip() and not session.title:
            session.title = title.strip()
            update_fields.append("title")
        if firmware_version.strip() and not session.firmware_version:
            session.firmware_version = firmware_version.strip()
            update_fields.append("firmware_version")
        if metadata and not session.metadata:
            session.metadata = metadata
            update_fields.append("metadata")
        if update_fields:
            update_fields.append("updated_at")
            session.save(update_fields=update_fields)
    else:
        session = RecordingSession.objects.create(
            id=session_id,
            device=device,
            state=SessionState.OPEN,
            title=title.strip(),
            started_at_utc=started_at_utc,
            started_monotonic_us=started_monotonic_us,
            firmware_version=firmware_version.strip() or device.firmware_version,
            metadata=metadata or {},
        )
        created = True

    if session.state == SessionState.OPEN:
        status_obj, _ = DeviceStatus.objects.select_for_update().get_or_create(device=device)
        status_obj.acquisition_state = AcquisitionState.RECORDING
        status_obj.active_session_id = session.id
        status_obj.last_heartbeat_at = timezone.now()
        status_obj.save(
            update_fields=["acquisition_state", "active_session_id", "last_heartbeat_at", "updated_at"]
        )

    return session, created


@transaction.atomic
def stop_device_session(
    *,
    device: Device,
    session_id: UUID,
    stopped_at_utc: datetime | None = None,
    stopped_monotonic_us: int | None = None,
    fault_closed: bool = False,
) -> RecordingSession:
    """Close a device recording session and update DeviceStatus."""
    session = RecordingSession.objects.select_for_update().filter(pk=session_id).first()
    if session is None:
        raise Http404("Recording session not found.")
    if session.device_id != device.pk:
        raise PermissionDenied("Session belongs to another device.")
    if session.is_archived:
        raise SessionConflictError("Cannot stop an archived session.")

    target_state = SessionState.FAULT_CLOSED if fault_closed else SessionState.CLOSED
    session.state = target_state
    if stopped_at_utc is not None:
        session.stopped_at_utc = stopped_at_utc
    if stopped_monotonic_us is not None:
        session.stopped_monotonic_us = stopped_monotonic_us
    session.save(update_fields=["state", "stopped_at_utc", "stopped_monotonic_us", "updated_at"])

    status_obj, _ = DeviceStatus.objects.select_for_update().get_or_create(device=device)
    status_obj.acquisition_state = AcquisitionState.FAULT if fault_closed else AcquisitionState.IDLE
    if status_obj.active_session_id == session.id:
        status_obj.active_session_id = None
    status_obj.last_heartbeat_at = timezone.now()
    status_obj.save(
        update_fields=["acquisition_state", "active_session_id", "last_heartbeat_at", "updated_at"]
    )
    return session


@transaction.atomic
def update_session_metadata(
    *,
    actor: User,
    session: RecordingSession,
    data: dict[str, Any],
    request: HttpRequest | None = None,
) -> RecordingSession:
    changed: list[str] = []
    for field in ("title", "notes"):
        if field in data:
            new_val = data[field].strip() if isinstance(data[field], str) else data[field]
            if getattr(session, field) != new_val:
                setattr(session, field, new_val)
                changed.append(field)
    if changed:
        session.save(update_fields=[*changed, "updated_at"])
        record_audit_event(
            actor=actor,
            action="session.updated",
            target_type="recording_session",
            target_id=str(session.id),
            metadata={"device_id": session.device_id, "fields": changed},
            request=request,
        )
    return session


@transaction.atomic
def archive_session(
    *,
    actor: User,
    session: RecordingSession,
    request: HttpRequest | None = None,
) -> RecordingSession:
    if session.archived_at is None:
        session.archived_at = timezone.now()
        session.archived_by = actor
        session.save(update_fields=["archived_at", "archived_by", "updated_at"])
        record_audit_event(
            actor=actor,
            action="session.archived",
            target_type="recording_session",
            target_id=str(session.id),
            metadata={"device_id": session.device_id},
            request=request,
        )
    return session


@transaction.atomic
def unarchive_session(
    *,
    actor: User,
    session: RecordingSession,
    request: HttpRequest | None = None,
) -> RecordingSession:
    if session.archived_at is not None:
        session.archived_at = None
        session.archived_by = None
        session.save(update_fields=["archived_at", "archived_by", "updated_at"])
        record_audit_event(
            actor=actor,
            action="session.unarchived",
            target_type="recording_session",
            target_id=str(session.id),
            metadata={"device_id": session.device_id},
            request=request,
        )
    return session


@transaction.atomic
def bulk_archive_or_unarchive_sessions(
    *,
    actor: User,
    session_ids: list[UUID],
    action: str,
    request: HttpRequest | None = None,
) -> list[RecordingSession]:
    """Atomically archive or restore up to 100 recording sessions inside the caller's scope."""
    unique_ids = list(dict.fromkeys(session_ids))
    sessions = list(
        scope_sessions_for_user(RecordingSession.objects.select_related("device"), actor)
        .select_for_update(of=("self",))
        .filter(pk__in=unique_ids)
    )
    if len(sessions) != len(unique_ids):
        raise Http404("One or more recording sessions were not found.")

    for session in sessions:
        if not can_archive_session(actor, session):
            raise PermissionDenied(
                "You do not have permission to archive or restore one or more selected sessions."
            )

    by_id = {session.id: session for session in sessions}
    ordered_sessions = [by_id[sid] for sid in unique_ids]
    now = timezone.now()
    changed_ids: list[str] = []

    for session in ordered_sessions:
        if action == "archive" and session.archived_at is None:
            session.archived_at = now
            session.archived_by = actor
            session.save(update_fields=["archived_at", "archived_by", "updated_at"])
            changed_ids.append(str(session.id))
        elif action == "unarchive" and session.archived_at is not None:
            session.archived_at = None
            session.archived_by = None
            session.save(update_fields=["archived_at", "archived_by", "updated_at"])
            changed_ids.append(str(session.id))

    if changed_ids:
        audit_action = "session.bulk_archived" if action == "archive" else "session.bulk_unarchived"
        record_audit_event(
            actor=actor,
            action=audit_action,
            target_type="recording_session",
            target_id="bulk",
            metadata={
                "action": action,
                "requested_count": len(unique_ids),
                "updated_count": len(changed_ids),
                "session_ids": changed_ids,
            },
            request=request,
        )

    return ordered_sessions


@transaction.atomic
def permanently_delete_session(
    *,
    actor: User,
    session: RecordingSession,
    request: HttpRequest | None = None,
) -> None:
    """Two-step superadmin purge for an already archived recording session."""
    if actor.role != UserRole.SUPERADMIN:
        raise PermissionDenied("Only superadmins can permanently delete recording sessions.")

    locked = (
        RecordingSession.objects.select_related("device")
        .select_for_update(of=("self",))
        .filter(pk=session.pk)
        .first()
    )
    if locked is None:
        raise Http404("Recording session not found.")
    if not locked.is_archived:
        raise SessionConflictError("Session must be archived before permanent deletion.")

    session_id_str = str(locked.id)
    summary: dict[str, Any] = {
        "device_id": locked.device_id,
        "device_serial": locked.device.serial_number,
        "title": locked.title,
        "state": locked.state,
        "batch_count": locked.batch_count,
        "imu_sample_count": locked.imu_sample_count,
        "gnss_sample_count": locked.gnss_sample_count,
        "environment_sample_count": locked.environment_sample_count,
        "archived_at": locked.archived_at.isoformat() if locked.archived_at else None,
    }
    locked.delete()
    record_audit_event(
        actor=actor,
        action="session.deleted",
        target_type="recording_session",
        target_id=session_id_str,
        metadata=summary,
        request=request,
    )
