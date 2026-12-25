from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib.auth.models import Group
from django.db import models
from django.db.models import Q
from django.utils import timezone


class SensorCategory(models.TextChoices):
    MOTION = "motion", "Motion"
    GNSS = "gnss", "GNSS"
    ENVIRONMENT = "environment", "Environment"
    POWER = "power", "Power"
    OTHER = "other", "Other"


class SensorType(models.Model):
    """Canonical sensor capability definition."""

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=SensorCategory.choices, default=SensorCategory.OTHER)
    default_unit = models.CharField(max_length=32, blank=True)
    description = models.TextField(blank=True)
    is_provisional = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["code"]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.code = self.code.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.code


class DeviceModel(models.Model):
    """Product/hardware configuration profile describing supported sensor capabilities."""

    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    hardware_revision = models.CharField(max_length=32, blank=True)
    min_firmware_version = models.CharField(max_length=32, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["code"]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.code} ({self.name})"


class DeviceModelSensor(models.Model):
    """Capability mapping between a DeviceModel and a SensorType."""

    device_model = models.ForeignKey(DeviceModel, on_delete=models.CASCADE, related_name="capabilities")
    sensor_type = models.ForeignKey(SensorType, on_delete=models.PROTECT, related_name="model_capabilities")
    is_optional = models.BooleanField(default=False)
    nominal_rate_hz = models.FloatField(null=True, blank=True)
    unit = models.CharField(max_length=32, blank=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["device_model", "sensor_type__code"]
        constraints = [
            models.UniqueConstraint(fields=["device_model", "sensor_type"], name="uniq_device_model_sensor"),
            models.CheckConstraint(
                condition=Q(nominal_rate_hz__isnull=True) | Q(nominal_rate_hz__gt=0),
                name="chk_model_sensor_nominal_rate_pos",
            ),
        ]


class RegistrationState(models.TextChoices):
    PROVISIONED = "provisioned", "Provisioned"
    ACTIVE = "active", "Active"
    SUSPENDED = "suspended", "Suspended"
    DECOMMISSIONED = "decommissioned", "Decommissioned"


class Device(models.Model):
    """Registered physical or simulated MotionNode unit."""

    serial_number = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=120, blank=True)
    device_model = models.ForeignKey(DeviceModel, on_delete=models.PROTECT, related_name="devices")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="owned_devices",
    )
    is_simulated = models.BooleanField(default=False)
    registration_state = models.CharField(
        max_length=20,
        choices=RegistrationState.choices,
        default=RegistrationState.ACTIVE,
        db_index=True,
    )
    firmware_version = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["serial_number"]

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.serial_number = self.serial_number.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.serial_number


class DeviceSensor(models.Model):
    """Actual sensor instance present/configured on a specific Device."""

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="installed_sensors")
    sensor_type = models.ForeignKey(SensorType, on_delete=models.PROTECT, related_name="device_sensors")
    channel = models.CharField(max_length=32, default="default")
    unit = models.CharField(max_length=32, blank=True)
    configured_rate_hz = models.FloatField(null=True, blank=True)
    is_enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ["device", "sensor_type__code", "channel"]
        constraints = [
            models.UniqueConstraint(
                fields=["device", "sensor_type", "channel"],
                name="uniq_device_sensor_channel",
            ),
            models.CheckConstraint(
                condition=Q(configured_rate_hz__isnull=True) | Q(configured_rate_hz__gt=0),
                name="chk_device_sensor_rate_pos",
            ),
        ]


class DeviceCredential(models.Model):
    """Per-device hashed authentication credential (at most one active per device)."""

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="credentials")
    key_id = models.CharField(max_length=40, unique=True, db_index=True)
    secret_hash = models.CharField(max_length=64)
    label = models.CharField(max_length=64, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issued_device_credentials",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["device"],
                condition=Q(revoked_at__isnull=True),
                name="uniq_active_credential_per_device",
            )
        ]


class AccessPermissionLevel(models.TextChoices):
    VIEWER = "viewer", "Viewer"
    OPERATOR = "operator", "Operator"
    MANAGER = "manager", "Manager"


class DeviceAccess(models.Model):
    """Explicit staff user or clearance-group grant to a specific device."""

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="access_grants")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="device_access_grants",
    )
    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="device_access_grants",
    )
    permission_level = models.CharField(
        max_length=20,
        choices=AccessPermissionLevel.choices,
        default=AccessPermissionLevel.VIEWER,
    )
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="granted_device_accesses",
    )
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["device", "id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    (Q(user__isnull=False) & Q(group__isnull=True))
                    | (Q(user__isnull=True) & Q(group__isnull=False))
                ),
                name="chk_device_access_user_xor_group",
            ),
            models.UniqueConstraint(
                fields=["device", "user"],
                condition=Q(user__isnull=False),
                name="uniq_device_access_user",
            ),
            models.UniqueConstraint(
                fields=["device", "group"],
                condition=Q(group__isnull=False),
                name="uniq_device_access_group",
            ),
        ]


class AcquisitionState(models.TextChoices):
    IDLE = "idle", "Idle"
    RECORDING = "recording", "Recording"
    FAULT = "fault", "Fault"


class SyncState(models.TextChoices):
    IDLE = "idle", "Idle"
    UPLOADING = "uploading", "Uploading"
    BACKLOG = "backlog", "Backlog"
    ERROR = "error", "Error"


class SupplySource(models.TextChoices):
    UNKNOWN = "unknown", "Unknown"
    BATTERY = "battery", "Battery"
    EXTERNAL = "external", "External"
    CHARGING = "charging", "Charging"


class DeviceStatus(models.Model):
    """Latest reported connectivity, acquisition, synchronization, and power diagnostics."""

    device = models.OneToOneField(Device, on_delete=models.CASCADE, related_name="status")
    last_heartbeat_at = models.DateTimeField(null=True, blank=True, db_index=True)
    acquisition_state = models.CharField(
        max_length=20,
        choices=AcquisitionState.choices,
        default=AcquisitionState.IDLE,
    )
    active_session_id = models.UUIDField(null=True, blank=True)
    sync_state = models.CharField(
        max_length=20,
        choices=SyncState.choices,
        default=SyncState.IDLE,
    )
    queued_batches = models.PositiveIntegerField(default=0)
    oldest_queued_at = models.DateTimeField(null=True, blank=True)
    last_upload_at = models.DateTimeField(null=True, blank=True)
    last_sync_error = models.CharField(max_length=500, blank=True)
    rssi_dbm = models.SmallIntegerField(null=True, blank=True)
    battery_mv = models.PositiveIntegerField(null=True, blank=True)
    battery_pct = models.FloatField(null=True, blank=True)
    supply_source = models.CharField(
        max_length=20,
        choices=SupplySource.choices,
        default=SupplySource.UNKNOWN,
    )
    sensor_faults = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["device"]

    @property
    def is_online(self) -> bool:
        if self.last_heartbeat_at is None:
            return False
        timeout = int(getattr(settings, "DEVICE_ONLINE_TIMEOUT_SECONDS", 45))
        return timezone.now() - self.last_heartbeat_at <= timedelta(seconds=timeout)
