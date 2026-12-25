from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from apps.devices.models import Device, DeviceStatus
from apps.telemetry.models import (
    EnvironmentalSample,
    GnssFix,
    ImuSample,
    QuarantinedBatch,
    RecordingSession,
    SessionState,
    TelemetryBatch,
)
from apps.telemetry.serializers import TelemetryBatchUploadSerializer, contains_forbidden_wifi_keys

SUPPORTED_SCHEMA_VERSIONS = (1,)


class BatchConflictError(APIException):
    status_code = 409
    default_detail = "Telemetry batch conflict."
    default_code = "batch_conflict"


class PayloadTooLargeError(APIException):
    status_code = 413
    default_detail = "Telemetry batch exceeds maximum allowed payload size."
    default_code = "payload_too_large"


def _parse_optional_uuid(raw_value: Any) -> UUID | None:
    if isinstance(raw_value, UUID):
        return raw_value
    if isinstance(raw_value, str):
        try:
            return UUID(raw_value.strip())
        except ValueError:
            return None
    return None


def _parse_optional_int(raw_value: Any) -> int | None:
    if isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, int):
        return raw_value
    return None


def _sanitize_error_detail(detail: Any) -> dict[str, Any]:
    if isinstance(detail, dict):
        return {str(k): _sanitize_error_value(v) for k, v in detail.items()}
    return {"error": _sanitize_error_value(detail)}


def _sanitize_error_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _sanitize_error_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_error_value(item) for item in value]
    return str(value)


def _record_quarantine(
    *,
    device: Device,
    raw_payload: Any,
    reason_code: str,
    error_detail: Any,
) -> QuarantinedBatch:
    raw_dict = raw_payload if isinstance(raw_payload, dict) else {"raw": str(raw_payload)[:4000]}
    return QuarantinedBatch.objects.create(
        device=device,
        batch_id=_parse_optional_uuid(raw_dict.get("batch_id")),
        session_id=_parse_optional_uuid(raw_dict.get("session_id")),
        schema_version=_parse_optional_int(raw_dict.get("schema_version")),
        reason_code=reason_code,
        error_detail=_sanitize_error_detail(error_detail),
        raw_payload=raw_dict,
    )


def _check_enabled_sensor_capabilities(
    device: Device,
    samples: dict[str, list[dict[str, Any]]],
) -> None:
    enabled_codes = set(
        device.installed_sensors.filter(is_enabled=True).values_list("sensor_type__code", flat=True)
    )
    missing: list[str] = []

    if samples.get("imu") and "imu" not in enabled_codes:
        missing.append("imu")
    if samples.get("gnss") and "gnss" not in enabled_codes:
        missing.append("gnss")

    env_samples = samples.get("environment", [])
    if env_samples:
        if (
            any(item.get("pressure_pa") is not None for item in env_samples)
            and "pressure" not in enabled_codes
        ):
            missing.append("pressure")
        if (
            any(item.get("temperature_c") is not None for item in env_samples)
            and "temperature" not in enabled_codes
        ):
            missing.append("temperature")
        if (
            any(item.get("relative_humidity_pct") is not None for item in env_samples)
            and "humidity" not in enabled_codes
        ):
            missing.append("humidity")

    if missing:
        missing_str = ", ".join(missing)
        raise ValidationError(
            {
                "samples": [
                    f"Device '{device.serial_number}' does not have enabled sensor capability: {missing_str}."
                ]
            }
        )


def _build_stream_ack(
    items: list[dict[str, Any]],
    inserted_count: int,
    deduplicated_count: int,
) -> dict[str, Any]:
    if not items:
        return {"first": None, "last": None, "inserted": 0, "deduplicated": 0}
    return {
        "first": int(items[0]["sequence"]),
        "last": int(items[-1]["sequence"]),
        "inserted": inserted_count,
        "deduplicated": deduplicated_count,
    }


def _existing_sequences(
    model_cls: type[ImuSample] | type[GnssFix] | type[EnvironmentalSample],
    session: RecordingSession,
    items: list[dict[str, Any]],
) -> set[int]:
    if not items:
        return set()
    min_seq = int(items[0]["sequence"])
    max_seq = int(items[-1]["sequence"])
    return set(
        model_cls.objects.filter(
            session=session,
            sequence__gte=min_seq,
            sequence__lte=max_seq,
        ).values_list("sequence", flat=True)
    )


def ingest_telemetry_batch(
    *,
    device: Device,
    raw_body_bytes: int,
    raw_data: Any,
) -> tuple[dict[str, Any], bool]:
    """Validate, quarantine on failure, and transactionally ingest a v1 telemetry batch."""
    max_bytes = int(getattr(settings, "TELEMETRY_MAX_BATCH_BYTES", 524288))
    if raw_body_bytes > max_bytes:
        raise PayloadTooLargeError(f"Batch payload exceeds maximum allowed size ({max_bytes} bytes).")

    forbidden_key = contains_forbidden_wifi_keys(raw_data)
    if forbidden_key is not None:
        raise ValidationError(
            {
                "non_field_errors": [
                    f"Field '{forbidden_key}' is forbidden: "
                    "Wi-Fi credentials must remain local to the device."
                ]
            }
        )

    if not isinstance(raw_data, dict):
        detail = {"non_field_errors": ["Batch payload must be a JSON object."]}
        _record_quarantine(
            device=device,
            raw_payload=raw_data,
            reason_code="validation_error",
            error_detail=detail,
        )
        raise ValidationError(detail)

    claimed_serial = raw_data.get("device_serial")
    if isinstance(claimed_serial, str) and claimed_serial.strip().upper() != device.serial_number:
        raise PermissionDenied("Device serial mismatch.")

    schema_version = raw_data.get("schema_version")
    if _parse_optional_int(schema_version) not in SUPPORTED_SCHEMA_VERSIONS:
        supported = list(SUPPORTED_SCHEMA_VERSIONS)
        detail = {
            "schema_version": [f"Unsupported telemetry schema_version. Supported versions: {supported}."]
        }
        _record_quarantine(
            device=device,
            raw_payload=raw_data,
            reason_code="unsupported_schema_version",
            error_detail=detail,
        )
        raise ValidationError(detail)

    serializer = TelemetryBatchUploadSerializer(data=raw_data)
    if not serializer.is_valid():
        _record_quarantine(
            device=device,
            raw_payload=raw_data,
            reason_code="validation_error",
            error_detail=serializer.errors,
        )
        raise ValidationError(serializer.errors)

    validated = serializer.validated_data
    samples: dict[str, list[dict[str, Any]]] = validated["samples"]

    try:
        _check_enabled_sensor_capabilities(device, samples)
    except ValidationError as exc:
        _record_quarantine(
            device=device,
            raw_payload=raw_data,
            reason_code="unsupported_sensor_capability",
            error_detail=exc.detail,
        )
        raise

    batch_id = validated["batch_id"]
    session_id = validated["session_id"]
    batch_sequence = int(validated["batch_sequence"])
    created_at_device_utc = validated.get("created_at_device_utc")
    imu_items = samples.get("imu", [])
    gnss_items = samples.get("gnss", [])
    env_items = samples.get("environment", [])

    with transaction.atomic():
        existing_batch = TelemetryBatch.objects.filter(device=device, batch_id=batch_id).first()
        if existing_batch is not None:
            if existing_batch.session_id != session_id or existing_batch.batch_sequence != batch_sequence:
                raise BatchConflictError(
                    "batch_id already exists with a different session_id or batch_sequence."
                )
            ack = {
                "batch_id": existing_batch.batch_id,
                "session_id": existing_batch.session_id,
                "schema_version": existing_batch.schema_version,
                "batch_sequence": existing_batch.batch_sequence,
                "duplicate": True,
                "accepted_sequences": existing_batch.accepted_sequences,
            }
            return ack, True

        session = RecordingSession.objects.select_for_update().filter(pk=session_id).first()
        if session is not None:
            if session.device_id != device.pk:
                raise PermissionDenied("Session belongs to another device.")
            if session.is_archived:
                raise BatchConflictError("Cannot ingest telemetry into an archived session.")
        else:
            session = RecordingSession.objects.create(
                id=session_id,
                device=device,
                state=SessionState.OPEN,
                started_at_utc=created_at_device_utc,
                firmware_version=device.firmware_version,
            )

        existing_imu = _existing_sequences(ImuSample, session, imu_items)
        existing_gnss = _existing_sequences(GnssFix, session, gnss_items)
        existing_env = _existing_sequences(EnvironmentalSample, session, env_items)

        new_imu_items = [item for item in imu_items if int(item["sequence"]) not in existing_imu]
        new_gnss_items = [item for item in gnss_items if int(item["sequence"]) not in existing_gnss]
        new_env_items = [item for item in env_items if int(item["sequence"]) not in existing_env]

        accepted_sequences = {
            "imu": _build_stream_ack(imu_items, len(new_imu_items), len(imu_items) - len(new_imu_items)),
            "gnss": _build_stream_ack(gnss_items, len(new_gnss_items), len(gnss_items) - len(new_gnss_items)),
            "environment": _build_stream_ack(
                env_items, len(new_env_items), len(env_items) - len(new_env_items)
            ),
        }

        batch = TelemetryBatch.objects.create(
            device=device,
            session=session,
            batch_id=batch_id,
            schema_version=int(validated["schema_version"]),
            batch_sequence=batch_sequence,
            first_sample_sequence=validated.get("first_sample_sequence"),
            last_sample_sequence=validated.get("last_sample_sequence"),
            created_at_device_utc=created_at_device_utc,
            imu_count=len(new_imu_items),
            gnss_count=len(new_gnss_items),
            environment_count=len(new_env_items),
            accepted_sequences=accepted_sequences,
            raw_payload=raw_data,
        )

        if new_imu_items:
            ImuSample.objects.bulk_create(
                [
                    ImuSample(
                        device=device,
                        session=session,
                        batch=batch,
                        sequence=int(item["sequence"]),
                        time_monotonic_us=int(item["time_monotonic_us"]),
                        time_utc=item.get("time_utc"),
                        accel_x_m_s2=item["accel_m_s2"][0],
                        accel_y_m_s2=item["accel_m_s2"][1],
                        accel_z_m_s2=item["accel_m_s2"][2],
                        gyro_x_rad_s=item["gyro_rad_s"][0],
                        gyro_y_rad_s=item["gyro_rad_s"][1],
                        gyro_z_rad_s=item["gyro_rad_s"][2],
                        mag_x_ut=item["mag_uT"][0] if item.get("mag_uT") is not None else None,
                        mag_y_ut=item["mag_uT"][1] if item.get("mag_uT") is not None else None,
                        mag_z_ut=item["mag_uT"][2] if item.get("mag_uT") is not None else None,
                        quat_w=item["quat_wxyz"][0] if item.get("quat_wxyz") is not None else None,
                        quat_x=item["quat_wxyz"][1] if item.get("quat_wxyz") is not None else None,
                        quat_y=item["quat_wxyz"][2] if item.get("quat_wxyz") is not None else None,
                        quat_z=item["quat_wxyz"][3] if item.get("quat_wxyz") is not None else None,
                    )
                    for item in new_imu_items
                ]
            )

        if new_gnss_items:
            GnssFix.objects.bulk_create(
                [
                    GnssFix(
                        device=device,
                        session=session,
                        batch=batch,
                        sequence=int(item["sequence"]),
                        time_monotonic_us=int(item["time_monotonic_us"]),
                        time_utc=item.get("time_utc"),
                        lat_deg=item.get("lat_deg"),
                        lon_deg=item.get("lon_deg"),
                        alt_m=item.get("alt_m"),
                        speed_m_s=item.get("speed_m_s"),
                        fix_quality=int(item.get("fix_quality", 0)),
                        satellites=item.get("satellites"),
                        hdop=item.get("hdop"),
                    )
                    for item in new_gnss_items
                ]
            )

        if new_env_items:
            EnvironmentalSample.objects.bulk_create(
                [
                    EnvironmentalSample(
                        device=device,
                        session=session,
                        batch=batch,
                        sequence=int(item["sequence"]),
                        time_monotonic_us=int(item["time_monotonic_us"]),
                        time_utc=item.get("time_utc"),
                        pressure_pa=item.get("pressure_pa"),
                        temperature_c=item.get("temperature_c"),
                        relative_humidity_pct=item.get("relative_humidity_pct"),
                    )
                    for item in new_env_items
                ]
            )

        session.batch_count += 1
        session.imu_sample_count += len(new_imu_items)
        session.gnss_sample_count += len(new_gnss_items)
        session.environment_sample_count += len(new_env_items)
        if new_imu_items:
            batch_min_mono = min(int(item["time_monotonic_us"]) for item in new_imu_items)
            batch_max_mono = max(int(item["time_monotonic_us"]) for item in new_imu_items)
            if session.first_monotonic_us is None or batch_min_mono < session.first_monotonic_us:
                session.first_monotonic_us = batch_min_mono
            if session.last_monotonic_us is None or batch_max_mono > session.last_monotonic_us:
                session.last_monotonic_us = batch_max_mono
        session.save(
            update_fields=[
                "batch_count",
                "imu_sample_count",
                "gnss_sample_count",
                "environment_sample_count",
                "first_monotonic_us",
                "last_monotonic_us",
                "updated_at",
            ]
        )

        now = timezone.now()
        status_obj, _ = DeviceStatus.objects.select_for_update().get_or_create(device=device)
        status_obj.last_upload_at = now
        status_obj.last_heartbeat_at = now
        status_obj.last_sync_error = ""
        status_obj.save(
            update_fields=["last_upload_at", "last_heartbeat_at", "last_sync_error", "updated_at"]
        )

    ack = {
        "batch_id": batch.batch_id,
        "session_id": batch.session_id,
        "schema_version": batch.schema_version,
        "batch_sequence": batch.batch_sequence,
        "duplicate": False,
        "accepted_sequences": batch.accepted_sequences,
    }
    return ack, False
