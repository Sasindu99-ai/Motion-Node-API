import math
from typing import Any

from django.conf import settings
from rest_framework import serializers

from apps.telemetry.models import (
    EnvironmentalSample,
    GnssFix,
    ImuSample,
    QuarantinedBatch,
    RecordingSession,
)

FORBIDDEN_WIFI_KEYS = frozenset(
    {"wifi_password", "wifi_ssid", "ssid", "psk", "passphrase", "wifi_credentials"}
)


def contains_forbidden_wifi_keys(raw_data: Any) -> str | None:
    """Recursively scan payload for forbidden Wi-Fi credential keys."""
    if isinstance(raw_data, dict):
        for key, value in raw_data.items():
            if str(key).lower() in FORBIDDEN_WIFI_KEYS:
                return str(key)
            nested = contains_forbidden_wifi_keys(value)
            if nested is not None:
                return nested
    elif isinstance(raw_data, list):
        for item in raw_data:
            nested = contains_forbidden_wifi_keys(item)
            if nested is not None:
                return nested
    return None


def _validate_finite(value: float, field_name: str) -> float:
    if not math.isfinite(value):
        raise serializers.ValidationError(f"{field_name} must be a finite number.")
    return value


def _validate_vector3(values: list[float], field_name: str) -> list[float]:
    if len(values) != 3:
        raise serializers.ValidationError(f"{field_name} must contain exactly 3 numbers.")
    for item in values:
        _validate_finite(item, field_name)
    return values


def _validate_quat_wxyz(values: list[float]) -> list[float]:
    if len(values) != 4:
        raise serializers.ValidationError("quat_wxyz must contain exactly 4 numbers [w, x, y, z].")
    for item in values:
        _validate_finite(item, "quat_wxyz")
    norm = math.sqrt(sum(v * v for v in values))
    if not (0.9 <= norm <= 1.1):
        raise serializers.ValidationError("quat_wxyz must be approximately unit length (norm in [0.9, 1.1]).")
    return values


class DeviceSessionStartSerializer(serializers.Serializer[dict[str, Any]]):
    session_id = serializers.UUIDField()
    device_serial = serializers.CharField(required=False, max_length=64)
    started_at_utc = serializers.DateTimeField(required=False, allow_null=True)
    started_monotonic_us = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    title = serializers.CharField(required=False, allow_blank=True, default="", max_length=160)
    firmware_version = serializers.CharField(required=False, allow_blank=True, default="", max_length=64)
    metadata = serializers.JSONField(required=False, default=dict)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        forbidden = contains_forbidden_wifi_keys(self.initial_data)
        if forbidden is not None:
            raise serializers.ValidationError(
                f"Field '{forbidden}' is forbidden: Wi-Fi credentials must remain local to the device."
            )
        metadata = attrs.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            raise serializers.ValidationError({"metadata": "metadata must be a JSON object."})
        return attrs


class DeviceSessionStopSerializer(serializers.Serializer[dict[str, Any]]):
    device_serial = serializers.CharField(required=False, max_length=64)
    stopped_at_utc = serializers.DateTimeField(required=False, allow_null=True)
    stopped_monotonic_us = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    fault_closed = serializers.BooleanField(required=False, default=False)


class ImuSampleInputSerializer(serializers.Serializer[dict[str, Any]]):
    sequence = serializers.IntegerField(min_value=0)
    time_monotonic_us = serializers.IntegerField(min_value=0)
    time_utc = serializers.DateTimeField(required=False, allow_null=True, default=None)
    accel_m_s2 = serializers.ListField(child=serializers.FloatField(), min_length=3, max_length=3)
    gyro_rad_s = serializers.ListField(child=serializers.FloatField(), min_length=3, max_length=3)
    mag_uT = serializers.ListField(
        child=serializers.FloatField(), min_length=3, max_length=3, required=False, allow_null=True
    )
    quat_wxyz = serializers.ListField(
        child=serializers.FloatField(), min_length=4, max_length=4, required=False, allow_null=True
    )

    def validate_accel_m_s2(self, value: list[float]) -> list[float]:
        return _validate_vector3(value, "accel_m_s2")

    def validate_gyro_rad_s(self, value: list[float]) -> list[float]:
        return _validate_vector3(value, "gyro_rad_s")

    def validate_mag_uT(self, value: list[float] | None) -> list[float] | None:
        if value is None:
            return None
        return _validate_vector3(value, "mag_uT")

    def validate_quat_wxyz(self, value: list[float] | None) -> list[float] | None:
        if value is None:
            return None
        return _validate_quat_wxyz(value)


class GnssFixInputSerializer(serializers.Serializer[dict[str, Any]]):
    sequence = serializers.IntegerField(min_value=0)
    time_monotonic_us = serializers.IntegerField(min_value=0)
    time_utc = serializers.DateTimeField(required=False, allow_null=True, default=None)
    lat_deg = serializers.FloatField(required=False, allow_null=True, min_value=-90.0, max_value=90.0)
    lon_deg = serializers.FloatField(required=False, allow_null=True, min_value=-180.0, max_value=180.0)
    alt_m = serializers.FloatField(required=False, allow_null=True, min_value=-1000.0, max_value=100000.0)
    speed_m_s = serializers.FloatField(required=False, allow_null=True, min_value=0.0, max_value=2000.0)
    fix_quality = serializers.IntegerField(required=False, default=0, min_value=0, max_value=9)
    satellites = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=64)
    hdop = serializers.FloatField(required=False, allow_null=True, min_value=0.0, max_value=100.0)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        for field in ("lat_deg", "lon_deg", "alt_m", "speed_m_s", "hdop"):
            val = attrs.get(field)
            if val is not None:
                _validate_finite(val, field)
        return attrs


class EnvironmentSampleInputSerializer(serializers.Serializer[dict[str, Any]]):
    sequence = serializers.IntegerField(min_value=0)
    time_monotonic_us = serializers.IntegerField(min_value=0)
    time_utc = serializers.DateTimeField(required=False, allow_null=True, default=None)
    pressure_pa = serializers.FloatField(
        required=False, allow_null=True, min_value=10000.0, max_value=200000.0
    )
    temperature_c = serializers.FloatField(required=False, allow_null=True, min_value=-80.0, max_value=150.0)
    relative_humidity_pct = serializers.FloatField(
        required=False, allow_null=True, min_value=0.0, max_value=100.0
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        values = [attrs.get("pressure_pa"), attrs.get("temperature_c"), attrs.get("relative_humidity_pct")]
        if all(v is None for v in values):
            raise serializers.ValidationError(
                "At least one of pressure_pa, temperature_c, or relative_humidity_pct is required."
            )
        for field in ("pressure_pa", "temperature_c", "relative_humidity_pct"):
            val = attrs.get(field)
            if val is not None:
                _validate_finite(val, field)
        return attrs


class TelemetrySamplesInputSerializer(serializers.Serializer[dict[str, Any]]):
    imu = ImuSampleInputSerializer(many=True, required=False, default=list)
    gnss = GnssFixInputSerializer(many=True, required=False, default=list)
    environment = EnvironmentSampleInputSerializer(many=True, required=False, default=list)


def _check_strictly_increasing_sequences(items: list[dict[str, Any]], stream_name: str) -> None:
    prev: int | None = None
    for item in items:
        seq = int(item["sequence"])
        if prev is not None and seq <= prev:
            raise serializers.ValidationError(
                {
                    "samples": {
                        stream_name: [f"Sequence numbers in '{stream_name}' must be strictly increasing."]
                    }
                }
            )
        prev = seq


class TelemetryBatchUploadSerializer(serializers.Serializer[dict[str, Any]]):
    schema_version = serializers.IntegerField(min_value=1)
    device_serial = serializers.CharField(max_length=64)
    session_id = serializers.UUIDField()
    batch_id = serializers.UUIDField()
    batch_sequence = serializers.IntegerField(min_value=0)
    first_sample_sequence = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    last_sample_sequence = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    created_at_device_utc = serializers.DateTimeField(required=False, allow_null=True, default=None)
    samples = TelemetrySamplesInputSerializer()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        samples: dict[str, list[dict[str, Any]]] = attrs["samples"]
        imu = samples.get("imu", [])
        gnss = samples.get("gnss", [])
        env = samples.get("environment", [])
        total = len(imu) + len(gnss) + len(env)

        if total == 0:
            raise serializers.ValidationError({"samples": ["Batch must contain at least one sample."]})

        max_samples = int(getattr(settings, "TELEMETRY_MAX_SAMPLES_PER_BATCH", 2000))
        if total > max_samples:
            raise serializers.ValidationError(
                {"samples": [f"Batch exceeds maximum allowed sample count ({max_samples})."]}
            )

        _check_strictly_increasing_sequences(imu, "imu")
        _check_strictly_increasing_sequences(gnss, "gnss")
        _check_strictly_increasing_sequences(env, "environment")

        first_seq = attrs.get("first_sample_sequence")
        last_seq = attrs.get("last_sample_sequence")
        if first_seq is not None and last_seq is not None and last_seq < first_seq:
            raise serializers.ValidationError(
                {"last_sample_sequence": ["last_sample_sequence must be >= first_sample_sequence."]}
            )
        return attrs


class AcceptedStreamSequencesSerializer(serializers.Serializer[dict[str, Any]]):
    first = serializers.IntegerField(allow_null=True)
    last = serializers.IntegerField(allow_null=True)
    inserted = serializers.IntegerField()
    deduplicated = serializers.IntegerField()


class AcceptedSequencesMapSerializer(serializers.Serializer[dict[str, Any]]):
    imu = AcceptedStreamSequencesSerializer()
    gnss = AcceptedStreamSequencesSerializer()
    environment = AcceptedStreamSequencesSerializer()


class TelemetryBatchAckSerializer(serializers.Serializer[dict[str, Any]]):
    batch_id = serializers.UUIDField()
    session_id = serializers.UUIDField()
    schema_version = serializers.IntegerField()
    batch_sequence = serializers.IntegerField()
    duplicate = serializers.BooleanField()
    accepted_sequences = AcceptedSequencesMapSerializer()


class RecordingSessionSerializer(serializers.ModelSerializer[RecordingSession]):
    device_serial = serializers.CharField(source="device.serial_number", read_only=True)
    is_archived = serializers.BooleanField(read_only=True)
    effective_imu_rate_hz = serializers.FloatField(read_only=True, allow_null=True)

    class Meta:
        model = RecordingSession
        fields = [
            "id",
            "device",
            "device_serial",
            "state",
            "title",
            "notes",
            "started_at_utc",
            "stopped_at_utc",
            "started_monotonic_us",
            "stopped_monotonic_us",
            "firmware_version",
            "metadata",
            "batch_count",
            "imu_sample_count",
            "gnss_sample_count",
            "environment_sample_count",
            "first_monotonic_us",
            "last_monotonic_us",
            "effective_imu_rate_hz",
            "is_archived",
            "archived_at",
            "archived_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class RecordingSessionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    title = serializers.CharField(required=False, allow_blank=True, max_length=160)
    notes = serializers.CharField(required=False, allow_blank=True)


class ImuSampleSerializer(serializers.ModelSerializer[ImuSample]):
    class Meta:
        model = ImuSample
        fields = [
            "sequence",
            "time_monotonic_us",
            "time_utc",
            "accel_x_m_s2",
            "accel_y_m_s2",
            "accel_z_m_s2",
            "gyro_x_rad_s",
            "gyro_y_rad_s",
            "gyro_z_rad_s",
            "mag_x_ut",
            "mag_y_ut",
            "mag_z_ut",
            "quat_w",
            "quat_x",
            "quat_y",
            "quat_z",
        ]


class GnssFixSerializer(serializers.ModelSerializer[GnssFix]):
    class Meta:
        model = GnssFix
        fields = [
            "sequence",
            "time_monotonic_us",
            "time_utc",
            "lat_deg",
            "lon_deg",
            "alt_m",
            "speed_m_s",
            "fix_quality",
            "satellites",
            "hdop",
        ]


class EnvironmentalSampleSerializer(serializers.ModelSerializer[EnvironmentalSample]):
    class Meta:
        model = EnvironmentalSample
        fields = [
            "sequence",
            "time_monotonic_us",
            "time_utc",
            "pressure_pa",
            "temperature_c",
            "relative_humidity_pct",
        ]


class SessionReadingsResponseSerializer(serializers.Serializer[dict[str, Any]]):
    session_id = serializers.UUIDField()
    stream = serializers.ChoiceField(choices=["imu", "gnss", "environment"])
    count = serializers.IntegerField()
    downsample_stride = serializers.IntegerField()
    next_sequence = serializers.IntegerField(allow_null=True)
    imu = ImuSampleSerializer(many=True, required=False)
    gnss = GnssFixSerializer(many=True, required=False)
    environment = EnvironmentalSampleSerializer(many=True, required=False)


class BulkSessionActionSerializer(serializers.Serializer[dict[str, Any]]):
    session_ids = serializers.ListField(
        child=serializers.UUIDField(),
        min_length=1,
        max_length=100,
    )
    action = serializers.ChoiceField(choices=["archive", "unarchive"])


class BulkSessionActionResponseSerializer(serializers.Serializer[dict[str, Any]]):
    action = serializers.ChoiceField(choices=["archive", "unarchive"])
    updated_count = serializers.IntegerField()
    sessions = RecordingSessionSerializer(many=True)


class QuarantinedBatchSerializer(serializers.ModelSerializer[QuarantinedBatch]):
    class Meta:
        model = QuarantinedBatch
        fields = [
            "id",
            "device",
            "batch_id",
            "session_id",
            "schema_version",
            "reason_code",
            "error_detail",
            "raw_payload",
            "received_at",
        ]
        read_only_fields = fields
