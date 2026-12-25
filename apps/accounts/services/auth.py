from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import HttpRequest
from rest_framework.exceptions import AuthenticationFailed, ValidationError

from apps.accounts.models import User
from apps.accounts.services.audit import record_audit_event

# Pre-computed dummy hash used when no user matches, equalizing password-check timing.
_DUMMY_PASSWORD_HASH = "pbkdf2_sha256$1000000$motionnodedummy$8eQ2uX7vH3yN4kP9tR1wZ6mB5cL0aS2dF4gH7jK9mN1="


def authenticate_by_email(*, request: HttpRequest, email: str, password: str) -> User:
    """Authenticate an active human user by normalized email and start a Django session."""
    normalized_email = email.strip().lower()
    user = User.objects.filter(email=normalized_email).first()

    if user is None:
        check_password(password, _DUMMY_PASSWORD_HASH)
        raise AuthenticationFailed("Invalid email or password.")

    if not user.check_password(password) or not user.is_active:
        raise AuthenticationFailed("Invalid email or password.")

    login(request, user)
    return user


def change_user_password(
    *,
    request: HttpRequest,
    user: User,
    current_password: str,
    new_password: str,
) -> None:
    """Verify current password, validate new password, update hash, and keep current session valid."""
    if not user.check_password(current_password):
        raise ValidationError({"current_password": ["Current password is incorrect."]})

    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        raise ValidationError({"new_password": list(exc.messages)}) from exc

    user.set_password(new_password)
    user.save(update_fields=["password"])
    update_session_auth_hash(request, user)
    record_audit_event(
        actor=user,
        action="auth.password_changed",
        target_type="user",
        target_id=user.pk,
        request=request,
    )
