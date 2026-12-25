from typing import TYPE_CHECKING

from django.contrib import admin

from .models import (
    Device,
    DeviceAccess,
    DeviceCredential,
    DeviceModel,
    DeviceModelSensor,
    DeviceSensor,
    DeviceStatus,
    SensorType,
)

if TYPE_CHECKING:
    _SensorTypeAdminBase = admin.ModelAdmin[SensorType]
    _DeviceModelAdminBase = admin.ModelAdmin[DeviceModel]
    _DeviceAdminBase = admin.ModelAdmin[Device]
    _DeviceCredentialAdminBase = admin.ModelAdmin[DeviceCredential]
    _DeviceAccessAdminBase = admin.ModelAdmin[DeviceAccess]
    _DeviceStatusAdminBase = admin.ModelAdmin[DeviceStatus]
else:
    _SensorTypeAdminBase = admin.ModelAdmin
    _DeviceModelAdminBase = admin.ModelAdmin
    _DeviceAdminBase = admin.ModelAdmin
    _DeviceCredentialAdminBase = admin.ModelAdmin
    _DeviceAccessAdminBase = admin.ModelAdmin
    _DeviceStatusAdminBase = admin.ModelAdmin


@admin.register(SensorType)
class SensorTypeAdmin(_SensorTypeAdminBase):
    list_display = ("code", "name", "category", "default_unit", "is_provisional")
    list_filter = ("category", "is_provisional")


@admin.register(DeviceModel)
class DeviceModelAdmin(_DeviceModelAdminBase):
    list_display = ("code", "name", "hardware_revision", "is_active")
    list_filter = ("is_active",)


@admin.register(Device)
class DeviceAdmin(_DeviceAdminBase):
    list_display = ("serial_number", "name", "device_model", "owner", "registration_state", "is_simulated")
    list_filter = ("registration_state", "is_simulated", "device_model")


@admin.register(DeviceCredential)
class DeviceCredentialAdmin(_DeviceCredentialAdminBase):
    list_display = ("key_id", "device", "label", "created_at", "last_used_at", "revoked_at")
    readonly_fields = ("key_id", "secret_hash", "issued_by", "created_at", "last_used_at", "revoked_at")


@admin.register(DeviceAccess)
class DeviceAccessAdmin(_DeviceAccessAdminBase):
    list_display = ("device", "user", "group", "permission_level", "expires_at")


@admin.register(DeviceStatus)
class DeviceStatusAdmin(_DeviceStatusAdminBase):
    list_display = ("device", "last_heartbeat_at", "acquisition_state", "sync_state", "queued_batches")


admin.site.register(DeviceModelSensor)
admin.site.register(DeviceSensor)
