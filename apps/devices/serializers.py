from typing import Any

from django.contrib.auth.models import Group
from rest_framework import serializers

from apps.accounts.models import User
from apps.devices.models import (
    AccessPermissionLevel,
    AcquisitionState,
    Device,
    DeviceAccess,
    DeviceCredential,
    DeviceModel,
    DeviceModelSensor,
    DeviceSensor,
    DeviceStatus,
    RegistrationState,
    SensorType,
    SupplySource,
    SyncState,
)

FORBIDDEN_WIFI_KEYS = frozenset(
    {"wifi_password", "wifi_ssid", "ssid", "psk", "passphrase", "wifi_credentials"}
)


def _reject_wifi_keys(raw_data: Any) -> None:
    if isinstance(raw_data, dict):
        for key, value in raw_data.items():
            if str(key).lower() in FORBIDDEN_WIFI_KEYS:
                raise serializers.ValidationError(
                    f"Field '{key}' is forbidden: Wi-Fi credentials must remain local to the device."
                )
            _reject_wifi_keys(value)
    elif isinstance(raw_data, list):
        for item in raw_data:
            _reject_wifi_keys(item)


class SensorTypeSerializer(serializers.ModelSerializer[SensorType]):
    class Meta:
        model = SensorType
        fields = [
            "id",
            "code",
            "name",
            "category",
            "default_unit",
            "description",
            "is_provisional",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class DeviceModelSensorInputSerializer(serializers.Serializer[dict[str, Any]]):
    sensor_type = serializers.SlugRelatedField(slug_field="code", queryset=SensorType.objects.all())
    is_optional = serializers.BooleanField(default=False)
    nominal_rate_hz = serializers.FloatField(required=False, allow_null=True, min_value=0.001)
    unit = serializers.CharField(required=False, allow_blank=True, default="", max_length=32)
    notes = serializers.CharField(required=False, allow_blank=True, default="", max_length=255)


class DeviceModelSensorReadSerializer(serializers.ModelSerializer[DeviceModelSensor]):
    sensor_code = serializers.CharField(source="sensor_type.code", read_only=True)
    sensor_name = serializers.CharField(source="sensor_type.name", read_only=True)
    category = serializers.CharField(source="sensor_type.category", read_only=True)

    class Meta:
        model = DeviceModelSensor
        fields = [
            "id",
            "sensor_code",
            "sensor_name",
            "category",
            "is_optional",
            "nominal_rate_hz",
            "unit",
            "notes",
        ]


class DeviceModelSerializer(serializers.ModelSerializer[DeviceModel]):
    capabilities = DeviceModelSensorReadSerializer(many=True, read_only=True)

    class Meta:
        model = DeviceModel
        fields = [
            "id",
            "code",
            "name",
            "hardware_revision",
            "min_firmware_version",
            "description",
            "is_active",
            "capabilities",
            "created_at",
        ]
        read_only_fields = ["id", "capabilities", "created_at"]


class DeviceModelWriteSerializer(serializers.Serializer[dict[str, Any]]):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    hardware_revision = serializers.CharField(required=False, allow_blank=True, default="", max_length=32)
    min_firmware_version = serializers.CharField(required=False, allow_blank=True, default="", max_length=32)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(default=True)
    capabilities = DeviceModelSensorInputSerializer(many=True, required=False, default=list)


class DeviceModelUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    name = serializers.CharField(required=False, max_length=120)
    hardware_revision = serializers.CharField(required=False, allow_blank=True, max_length=32)
    min_firmware_version = serializers.CharField(required=False, allow_blank=True, max_length=32)
    description = serializers.CharField(required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)
    capabilities = DeviceModelSensorInputSerializer(many=True, required=False)


class DeviceSensorInputSerializer(serializers.Serializer[dict[str, Any]]):
    sensor_type = serializers.SlugRelatedField(slug_field="code", queryset=SensorType.objects.all())
    channel = serializers.CharField(required=False, default="default", max_length=32)
    unit = serializers.CharField(required=False, allow_blank=True, default="", max_length=32)
    configured_rate_hz = serializers.FloatField(required=False, allow_null=True, min_value=0.001)
    is_enabled = serializers.BooleanField(default=True)


class DeviceSensorReadSerializer(serializers.ModelSerializer[DeviceSensor]):
    sensor_code = serializers.CharField(source="sensor_type.code", read_only=True)
    sensor_name = serializers.CharField(source="sensor_type.name", read_only=True)

    class Meta:
        model = DeviceSensor
        fields = ["id", "sensor_code", "sensor_name", "channel", "unit", "configured_rate_hz", "is_enabled"]


class DeviceStatusSerializer(serializers.ModelSerializer[DeviceStatus]):
    is_online = serializers.BooleanField(read_only=True)

    class Meta:
        model = DeviceStatus
        fields = [
            "is_online",
            "last_heartbeat_at",
            "acquisition_state",
            "active_session_id",
            "sync_state",
            "queued_batches",
            "oldest_queued_at",
            "last_upload_at",
            "last_sync_error",
            "rssi_dbm",
            "battery_mv",
            "battery_pct",
            "supply_source",
            "sensor_faults",
            "updated_at",
        ]


class DeviceCredentialSummarySerializer(serializers.ModelSerializer[DeviceCredential]):
    class Meta:
        model = DeviceCredential
        fields = ["id", "key_id", "label", "created_at", "last_used_at", "revoked_at"]


class DeviceSerializer(serializers.ModelSerializer[Device]):
    device_model_code = serializers.CharField(source="device_model.code", read_only=True)
    owner_email = serializers.EmailField(source="owner.email", read_only=True, allow_null=True)
    installed_sensors = DeviceSensorReadSerializer(many=True, read_only=True)
    status = DeviceStatusSerializer(read_only=True)

    class Meta:
        model = Device
        fields = [
            "id",
            "serial_number",
            "name",
            "device_model",
            "device_model_code",
            "owner",
            "owner_email",
            "is_simulated",
            "registration_state",
            "firmware_version",
            "installed_sensors",
            "status",
            "created_at",
            "updated_at",
        ]


class DeviceRegisterSerializer(serializers.Serializer[dict[str, Any]]):
    serial_number = serializers.CharField(max_length=64)
    name = serializers.CharField(required=False, allow_blank=True, default="", max_length=120)
    device_model = serializers.SlugRelatedField(slug_field="code", queryset=DeviceModel.objects.all())
    owner = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), required=False, allow_null=True)
    is_simulated = serializers.BooleanField(default=False)
    firmware_version = serializers.CharField(required=False, allow_blank=True, default="", max_length=64)
    auto_populate_sensors = serializers.BooleanField(default=True)
    installed_sensors = DeviceSensorInputSerializer(many=True, required=False)


class DeviceRegisterResponseSerializer(serializers.Serializer[dict[str, Any]]):
    device = DeviceSerializer()
    device_token = serializers.CharField()
    credential = DeviceCredentialSummarySerializer()


class DeviceUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    name = serializers.CharField(required=False, allow_blank=True, max_length=120)
    owner = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), required=False, allow_null=True)
    registration_state = serializers.ChoiceField(choices=RegistrationState.choices, required=False)
    firmware_version = serializers.CharField(required=False, allow_blank=True, max_length=64)
    is_simulated = serializers.BooleanField(required=False)
    installed_sensors = DeviceSensorInputSerializer(many=True, required=False)


class CredentialRotateSerializer(serializers.ModelSerializer[DeviceCredential]):
    class Meta:
        model = DeviceCredential
        fields = ["label"]


class CredentialIssuedResponseSerializer(serializers.Serializer[dict[str, Any]]):
    device_token = serializers.CharField()
    credential = DeviceCredentialSummarySerializer()


class DeviceAccessSerializer(serializers.ModelSerializer[DeviceAccess]):
    user_email = serializers.EmailField(source="user.email", read_only=True, allow_null=True)
    group_name = serializers.CharField(source="group.name", read_only=True, allow_null=True)

    class Meta:
        model = DeviceAccess
        fields = [
            "id",
            "device",
            "user",
            "user_email",
            "group",
            "group_name",
            "permission_level",
            "expires_at",
            "created_at",
        ]


class DeviceAccessCreateSerializer(serializers.Serializer[dict[str, Any]]):
    user = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), required=False, allow_null=True)
    group = serializers.PrimaryKeyRelatedField(queryset=Group.objects.all(), required=False, allow_null=True)
    permission_level = serializers.ChoiceField(
        choices=AccessPermissionLevel.choices, default=AccessPermissionLevel.VIEWER
    )
    expires_at = serializers.DateTimeField(required=False, allow_null=True)


class DeviceHeartbeatSerializer(serializers.Serializer[dict[str, Any]]):
    device_serial = serializers.CharField(required=False, max_length=64)
    firmware_version = serializers.CharField(required=False, allow_blank=True, max_length=64)
    acquisition_state = serializers.ChoiceField(choices=AcquisitionState.choices, required=False)
    active_session_id = serializers.UUIDField(required=False, allow_null=True)
    sync_state = serializers.ChoiceField(choices=SyncState.choices, required=False)
    queued_batches = serializers.IntegerField(required=False, min_value=0)
    oldest_queued_at = serializers.DateTimeField(required=False, allow_null=True)
    last_upload_at = serializers.DateTimeField(required=False, allow_null=True)
    last_sync_error = serializers.CharField(required=False, allow_blank=True, max_length=500)
    rssi_dbm = serializers.IntegerField(required=False, allow_null=True, min_value=-127, max_value=0)
    battery_mv = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=30000)
    battery_pct = serializers.FloatField(required=False, allow_null=True, min_value=0.0, max_value=100.0)
    supply_source = serializers.ChoiceField(choices=SupplySource.choices, required=False)
    sensor_faults = serializers.ListField(child=serializers.CharField(max_length=120), required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_wifi_keys(self.initial_data)
        return attrs


class DeviceConfigResponseSerializer(serializers.Serializer[dict[str, Any]]):
    device_serial = serializers.CharField()
    device_model = serializers.CharField()
    heartbeat_interval_seconds = serializers.IntegerField()
    sensors = DeviceSensorReadSerializer(many=True)
