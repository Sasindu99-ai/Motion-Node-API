import hashlib
import hmac
from typing import Any

from django.utils import timezone
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.request import Request

from apps.devices.models import Device, DeviceCredential, RegistrationState


class DevicePrincipal:
    """Machine identity attached to request.user for authenticated device requests."""

    def __init__(self, device: Device, credential: DeviceCredential) -> None:
        self.device = device
        self.credential = credential
        self.is_authenticated = True
        self.is_active = device.registration_state == RegistrationState.ACTIVE

    @property
    def pk(self) -> int:
        return self.device.pk

    def __str__(self) -> str:
        return f"Device:{self.device.serial_number}"


def hash_device_secret(raw_secret: str) -> str:
    return hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()


class DeviceTokenAuthentication(BaseAuthentication):
    """Authenticate device requests via `Authorization: Device <key_id>.<secret>`."""

    keyword = "Device"

    def authenticate_header(self, request: Request) -> str:
        return self.keyword

    def authenticate(self, request: Request) -> tuple[DevicePrincipal, DeviceCredential] | None:
        auth_header = request.META.get("HTTP_AUTHORIZATION", "")
        if not auth_header:
            return None

        parts = auth_header.split(" ", 1)
        if len(parts) != 2 or parts[0] != self.keyword:
            return None

        token = parts[1].strip()
        if "." not in token:
            raise AuthenticationFailed("Invalid device credential format.")

        key_id, raw_secret = token.split(".", 1)
        if not key_id or not raw_secret:
            raise AuthenticationFailed("Invalid device credential format.")

        credential = (
            DeviceCredential.objects.select_related("device", "device__status", "device__device_model")
            .filter(key_id=key_id, revoked_at__isnull=True)
            .first()
        )
        if credential is None:
            raise AuthenticationFailed("Invalid or revoked device credential.")

        expected_hash = credential.secret_hash
        provided_hash = hash_device_secret(raw_secret)
        if not hmac.compare_digest(expected_hash, provided_hash):
            raise AuthenticationFailed("Invalid or revoked device credential.")

        if credential.device.registration_state != RegistrationState.ACTIVE:
            raise PermissionDenied("Device is not active.")

        DeviceCredential.objects.filter(pk=credential.pk).update(last_used_at=timezone.now())
        return (DevicePrincipal(credential.device, credential), credential)


class DeviceTokenScheme(OpenApiAuthenticationExtension):  # type: ignore[no-untyped-call]
    target_class = "apps.devices.authentication.DeviceTokenAuthentication"
    name = "DeviceTokenAuth"

    def get_security_definition(self, auto_schema: Any) -> dict[str, Any]:
        return {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": "Per-device token formatted as `Device <key_id>.<secret>`.",
        }
