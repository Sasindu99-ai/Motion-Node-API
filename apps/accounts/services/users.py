import secrets
from typing import Any

from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User, UserRole
from apps.accounts.services.audit import record_audit_event


def _derive_unique_username(email: str) -> str:
    local_part = email.split("@", 1)[0][:120] or "user"
    candidate = local_part
    while User.objects.filter(username=candidate).exists():
        candidate = f"{local_part[:110]}-{secrets.token_hex(4)}"
    return candidate


def _revoke_user_sessions(user_id: int) -> None:
    """Delete active DB-backed sessions belonging to the given user."""
    target_id = str(user_id)
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        if session.get_decoded().get("_auth_user_id") == target_id:
            session.delete()


@transaction.atomic
def create_managed_user(
    *,
    actor: User,
    email: str,
    password: str,
    first_name: str = "",
    last_name: str = "",
    role: str = UserRole.USER,
    request: HttpRequest | None = None,
) -> User:
    """Create a user account as a superadmin and record an audit event."""
    normalized_email = email.strip().lower()
    if User.objects.filter(email=normalized_email).exists():
        raise ValidationError({"email": ["A user with this email already exists."]})

    temp_user = User(
        username=_derive_unique_username(normalized_email),
        email=normalized_email,
        first_name=first_name.strip(),
        last_name=last_name.strip(),
        role=role,
    )
    try:
        validate_password(password, user=temp_user)
    except DjangoValidationError as exc:
        raise ValidationError({"password": list(exc.messages)}) from exc

    temp_user.set_password(password)
    temp_user.save()

    record_audit_event(
        actor=actor,
        action="user.created",
        target_type="user",
        target_id=temp_user.pk,
        metadata={"role": temp_user.role, "is_active": temp_user.is_active},
        request=request,
    )
    return temp_user


@transaction.atomic
def update_managed_user(
    *,
    actor: User,
    target_user: User,
    data: dict[str, Any],
    request: HttpRequest | None = None,
) -> User:
    """Update managed user attributes with self-lockout protection and session revocation."""
    if actor.pk == target_user.pk:
        if data.get("is_active") is False:
            raise ValidationError({"is_active": ["You cannot deactivate your own account."]})
        if "role" in data and data["role"] != UserRole.SUPERADMIN:
            raise ValidationError({"role": ["You cannot demote your own superadmin role."]})

    previous_role = target_user.role
    previous_active = target_user.is_active
    changed_fields: dict[str, Any] = {}

    for field in ("first_name", "last_name", "role", "is_active"):
        if field in data:
            new_value = data[field].strip() if isinstance(data[field], str) else data[field]
            if getattr(target_user, field) != new_value:
                changed_fields[field] = {"from": getattr(target_user, field), "to": new_value}
                setattr(target_user, field, new_value)

    if changed_fields:
        target_user.save(update_fields=list(changed_fields.keys()))
        if target_user.is_active is False or (previous_role != target_user.role) or not previous_active:
            if not target_user.is_active or previous_role != target_user.role:
                _revoke_user_sessions(target_user.pk)

        record_audit_event(
            actor=actor,
            action="user.updated",
            target_type="user",
            target_id=target_user.pk,
            metadata={"changes": changed_fields},
            request=request,
        )

    return target_user
