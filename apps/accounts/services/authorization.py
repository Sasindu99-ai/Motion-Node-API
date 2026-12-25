from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

from apps.accounts.models import User, UserRole


def is_superadmin(user: AbstractBaseUser | AnonymousUser | None) -> bool:
    return bool(
        isinstance(user, User)
        and user.is_authenticated
        and user.is_active
        and user.role == UserRole.SUPERADMIN
    )


def is_staff_or_superadmin(user: AbstractBaseUser | AnonymousUser | None) -> bool:
    return bool(
        isinstance(user, User)
        and user.is_authenticated
        and user.is_active
        and user.role in (UserRole.STAFF, UserRole.SUPERADMIN)
    )
