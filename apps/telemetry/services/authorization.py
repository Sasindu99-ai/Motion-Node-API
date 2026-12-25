from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.accounts.models import User, UserRole
from apps.devices.models import AccessPermissionLevel, Device, DeviceAccess
from apps.devices.services.authorization import scope_devices_for_user
from apps.telemetry.models import RecordingSession


def scope_sessions_for_user(
    queryset: QuerySet[RecordingSession],
    user: AbstractBaseUser | AnonymousUser | None,
) -> QuerySet[RecordingSession]:
    """Filter recording sessions to devices visible to the authenticated user."""
    visible_devices = scope_devices_for_user(Device.objects.all(), user)
    return queryset.filter(device__in=visible_devices)


def _has_active_staff_grant(
    user: User,
    device: Device,
    levels: tuple[str, ...],
) -> bool:
    now = timezone.now()
    return (
        DeviceAccess.objects.filter(
            Q(user=user) | Q(group__in=user.groups.all()),
            device=device,
            permission_level__in=levels,
        )
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .exists()
    )


def can_edit_session_notes(
    user: AbstractBaseUser | AnonymousUser | None,
    session: RecordingSession,
) -> bool:
    """Return True if user may update session title/notes."""
    if not isinstance(user, User) or not user.is_authenticated or not user.is_active:
        return False
    if user.role == UserRole.SUPERADMIN or session.device.owner_id == user.pk:
        return True
    if user.role == UserRole.STAFF:
        return _has_active_staff_grant(
            user,
            session.device,
            (AccessPermissionLevel.OPERATOR, AccessPermissionLevel.MANAGER),
        )
    return False


def can_archive_session(
    user: AbstractBaseUser | AnonymousUser | None,
    session: RecordingSession,
) -> bool:
    """Return True if user may archive or unarchive a recording session."""
    if not isinstance(user, User) or not user.is_authenticated or not user.is_active:
        return False
    if user.role == UserRole.SUPERADMIN or session.device.owner_id == user.pk:
        return True
    if user.role == UserRole.STAFF:
        return _has_active_staff_grant(
            user,
            session.device,
            (AccessPermissionLevel.MANAGER,),
        )
    return False


def can_view_quarantined_batches(
    user: AbstractBaseUser | AnonymousUser | None,
    device: Device,
) -> bool:
    """Return True if user may inspect quarantined batch diagnostics for a device."""
    if not isinstance(user, User) or not user.is_authenticated or not user.is_active:
        return False
    if user.role == UserRole.SUPERADMIN or device.owner_id == user.pk:
        return True
    if user.role == UserRole.STAFF:
        return _has_active_staff_grant(
            user,
            device,
            (AccessPermissionLevel.MANAGER,),
        )
    return False
