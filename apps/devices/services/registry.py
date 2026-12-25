from typing import Any

from django.contrib.auth.models import Group
from django.db import transaction
from django.http import HttpRequest
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User, UserRole
from apps.accounts.services.audit import record_audit_event
from apps.devices.models import (
    AccessPermissionLevel,
    Device,
    DeviceAccess,
    DeviceModel,
    DeviceModelSensor,
    DeviceSensor,
    DeviceStatus,
    SensorType,
)
from apps.devices.services.credentials import issue_device_credential


@transaction.atomic
def create_device_model(
    *,
    actor: User,
    code: str,
    name: str,
    hardware_revision: str = "",
    min_firmware_version: str = "",
    description: str = "",
    is_active: bool = True,
    capabilities: list[dict[str, Any]] | None = None,
    request: HttpRequest | None = None,
) -> DeviceModel:
    normalized_code = code.strip().upper()
    if DeviceModel.objects.filter(code=normalized_code).exists():
        raise ValidationError({"code": ["A device model with this code already exists."]})

    model = DeviceModel.objects.create(
        code=normalized_code,
        name=name.strip(),
        hardware_revision=hardware_revision.strip(),
        min_firmware_version=min_firmware_version.strip(),
        description=description.strip(),
        is_active=is_active,
    )
    if capabilities:
        _sync_model_capabilities(model, capabilities)

    record_audit_event(
        actor=actor,
        action="device_model.created",
        target_type="device_model",
        target_id=model.pk,
        metadata={"code": model.code},
        request=request,
    )
    return model


@transaction.atomic
def update_device_model(
    *,
    actor: User,
    device_model: DeviceModel,
    data: dict[str, Any],
    request: HttpRequest | None = None,
) -> DeviceModel:
    for field in ("name", "hardware_revision", "min_firmware_version", "description", "is_active"):
        if field in data:
            val = data[field].strip() if isinstance(data[field], str) else data[field]
            setattr(device_model, field, val)
    device_model.save()

    if "capabilities" in data and data["capabilities"] is not None:
        _sync_model_capabilities(device_model, data["capabilities"])

    record_audit_event(
        actor=actor,
        action="device_model.updated",
        target_type="device_model",
        target_id=device_model.pk,
        metadata={"code": device_model.code},
        request=request,
    )
    return device_model


def _sync_model_capabilities(device_model: DeviceModel, capabilities: list[dict[str, Any]]) -> None:
    seen_codes: set[str] = set()
    device_model.capabilities.all().delete()
    for item in capabilities:
        sensor_type: SensorType = item["sensor_type"]
        if sensor_type.code in seen_codes:
            raise ValidationError({"capabilities": [f"Duplicate sensor capability '{sensor_type.code}'."]})
        seen_codes.add(sensor_type.code)
        DeviceModelSensor.objects.create(
            device_model=device_model,
            sensor_type=sensor_type,
            is_optional=bool(item.get("is_optional", False)),
            nominal_rate_hz=item.get("nominal_rate_hz"),
            unit=item.get("unit", sensor_type.default_unit),
            notes=item.get("notes", ""),
        )


@transaction.atomic
def register_device(
    *,
    actor: User,
    serial_number: str,
    device_model: DeviceModel,
    name: str = "",
    owner: User | None = None,
    is_simulated: bool = False,
    firmware_version: str = "",
    installed_sensors: list[dict[str, Any]] | None = None,
    auto_populate_sensors: bool = True,
    request: HttpRequest | None = None,
) -> tuple[Device, str]:
    normalized_serial = serial_number.strip().upper()
    if Device.objects.filter(serial_number=normalized_serial).exists():
        raise ValidationError({"serial_number": ["A device with this serial number already exists."]})

    device = Device.objects.create(
        serial_number=normalized_serial,
        name=name.strip(),
        device_model=device_model,
        owner=owner,
        is_simulated=is_simulated,
        firmware_version=firmware_version.strip(),
    )
    DeviceStatus.objects.create(device=device)

    if installed_sensors is not None:
        _sync_device_sensors(device, installed_sensors)
    elif auto_populate_sensors:
        for cap in device_model.capabilities.select_related("sensor_type").filter(is_optional=False):
            DeviceSensor.objects.create(
                device=device,
                sensor_type=cap.sensor_type,
                unit=cap.unit or cap.sensor_type.default_unit,
                configured_rate_hz=cap.nominal_rate_hz,
            )

    _, raw_token = issue_device_credential(
        device=device,
        actor=actor,
        label="initial",
        request=request,
    )

    record_audit_event(
        actor=actor,
        action="device.registered",
        target_type="device",
        target_id=device.pk,
        metadata={"serial_number": device.serial_number, "model": device_model.code},
        request=request,
    )
    return device, raw_token


@transaction.atomic
def update_device(
    *,
    actor: User,
    device: Device,
    data: dict[str, Any],
    request: HttpRequest | None = None,
) -> Device:
    is_superadmin = actor.role == UserRole.SUPERADMIN
    if not is_superadmin:
        forbidden = [k for k in ("owner", "registration_state", "installed_sensors") if k in data]
        if forbidden:
            err_key: str = forbidden[0]
            raise ValidationError(
                {err_key: ["Only a superadmin can modify ownership, registration state, or sensors."]}
            )

    changed: list[str] = []
    for field in ("name", "owner", "registration_state", "firmware_version", "is_simulated"):
        if field in data:
            val = data[field].strip() if isinstance(data[field], str) else data[field]
            if getattr(device, field) != val:
                setattr(device, field, val)
                changed.append(field)

    if changed:
        device.save()

    if "installed_sensors" in data and data["installed_sensors"] is not None:
        _sync_device_sensors(device, data["installed_sensors"])
        changed.append("installed_sensors")

    if changed:
        record_audit_event(
            actor=actor,
            action="device.updated",
            target_type="device",
            target_id=device.pk,
            metadata={"fields": changed},
            request=request,
        )
    return device


def _sync_device_sensors(device: Device, sensors: list[dict[str, Any]]) -> None:
    allowed_ids = set(device.device_model.capabilities.values_list("sensor_type_id", flat=True))
    device.installed_sensors.all().delete()
    for item in sensors:
        sensor_type: SensorType = item["sensor_type"]
        if sensor_type.pk not in allowed_ids:
            raise ValidationError(
                {
                    "installed_sensors": [
                        f"Sensor '{sensor_type.code}' is not supported by model '{device.device_model.code}'."
                    ]
                }
            )
        DeviceSensor.objects.create(
            device=device,
            sensor_type=sensor_type,
            channel=item.get("channel", "default"),
            unit=item.get("unit", sensor_type.default_unit),
            configured_rate_hz=item.get("configured_rate_hz"),
            is_enabled=bool(item.get("is_enabled", True)),
        )


@transaction.atomic
def create_access_grant(
    *,
    actor: User,
    device: Device,
    user: User | None = None,
    group: Group | None = None,
    permission_level: str = AccessPermissionLevel.VIEWER,
    expires_at: Any = None,
    request: HttpRequest | None = None,
) -> DeviceAccess:
    if (user is None and group is None) or (user is not None and group is not None):
        raise ValidationError({"non_field_errors": ["Specify exactly one of user or group."]})

    if user is not None:
        if user.role != UserRole.STAFF:
            raise ValidationError({"user": ["Direct device access grants may only target staff users."]})
        if DeviceAccess.objects.filter(device=device, user=user).exists():
            raise ValidationError({"user": ["An access grant already exists for this staff user."]})

    if group is not None and DeviceAccess.objects.filter(device=device, group=group).exists():
        raise ValidationError({"group": ["An access grant already exists for this group."]})

    grant = DeviceAccess.objects.create(
        device=device,
        user=user,
        group=group,
        permission_level=permission_level,
        granted_by=actor,
        expires_at=expires_at,
    )
    record_audit_event(
        actor=actor,
        action="device.access_granted",
        target_type="device",
        target_id=device.pk,
        metadata={
            "grant_id": grant.pk,
            "user_id": user.pk if user else None,
            "group_id": group.pk if group else None,
            "permission_level": permission_level,
        },
        request=request,
    )
    return grant


@transaction.atomic
def revoke_access_grant(
    *,
    actor: User,
    grant: DeviceAccess,
    request: HttpRequest | None = None,
) -> None:
    device_id = grant.device_id
    grant_id = grant.pk
    grant.delete()
    record_audit_event(
        actor=actor,
        action="device.access_revoked",
        target_type="device",
        target_id=device_id,
        metadata={"grant_id": grant_id},
        request=request,
    )
