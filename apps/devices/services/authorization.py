from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.accounts.models import User, UserRole
from apps.devices.models import AccessPermissionLevel, Device, DeviceAccess


def scope_devices_for_user(
    queryset: QuerySet[Device],
    user: AbstractBaseUser | AnonymousUser | None,
) -> QuerySet[Device]:
    """Enforce owner, staff/group grant, and superadmin visibility at the queryset level."""
    if not isinstance(user, User) or not user.is_authenticated or not user.is_active:
        return queryset.none()

    if user.role == UserRole.SUPERADMIN:
        return queryset

    if user.role == UserRole.USER:
        return queryset.filter(owner=user)

    if user.role == UserRole.STAFF:
        now = timezone.now()
        not_expired = Q(access_grants__expires_at__isnull=True) | Q(access_grants__expires_at__gt=now)
        user_grant = Q(access_grants__user=user) & not_expired
        group_grant = Q(access_grants__group__in=user.groups.all()) & not_expired
        return queryset.filter(Q(owner=user) | user_grant | group_grant).distinct()

    return queryset.none()


def can_edit_device_metadata(user: AbstractBaseUser | AnonymousUser | None, device: Device) -> bool:
    """Return True if user may edit device metadata (name) via PATCH."""
    if not isinstance(user, User) or not user.is_authenticated or not user.is_active:
        return False
    if user.role == UserRole.SUPERADMIN:
        return True
    if device.owner_id == user.pk:
        return True
    if user.role == UserRole.STAFF:
        now = timezone.now()
        return (
            DeviceAccess.objects.filter(
                Q(user=user) | Q(group__in=user.groups.all()),
                device=device,
                permission_level=AccessPermissionLevel.MANAGER,
            )
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
            .exists()
        )
    return False
