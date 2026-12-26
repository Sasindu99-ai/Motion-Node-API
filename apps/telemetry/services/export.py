import csv
import io
import json
import re
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from django.db.models import QuerySet

from apps.telemetry.models import EnvironmentalSample, GnssFix, ImuSample, RecordingSession

EXPORT_CHUNK_SIZE = 2000

STREAM_FIELDS: dict[str, tuple[str, ...]] = {
    "imu": (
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
    ),
    "gnss": (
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
    ),
    "environment": (
        "sequence",
        "time_monotonic_us",
        "time_utc",
        "pressure_pa",
        "temperature_c",
        "relative_humidity_pct",
    ),
}

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _safe_filename_part(raw: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", raw.strip()).strip("_")
    return cleaned or "device"


def _serialize_csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _serialize_json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _filtered_stream_queryset(
    session: RecordingSession,
    stream: str,
    start_monotonic_us: int | None = None,
    end_monotonic_us: int | None = None,
) -> QuerySet[Any]:
    if stream == "imu":
        qs: QuerySet[Any] = ImuSample.objects.filter(session=session)
    elif stream == "gnss":
        qs = GnssFix.objects.filter(session=session)
    elif stream == "environment":
        qs = EnvironmentalSample.objects.filter(session=session)
    else:
        raise ValueError(f"Unsupported telemetry stream: {stream}")

    if start_monotonic_us is not None:
        qs = qs.filter(time_monotonic_us__gte=start_monotonic_us)
    if end_monotonic_us is not None:
        qs = qs.filter(time_monotonic_us__lte=end_monotonic_us)
    return qs.order_by("sequence")


def _build_session_metadata(
    session: RecordingSession,
    *,
    stream: str | None,
    start_monotonic_us: int | None,
    end_monotonic_us: int | None,
) -> dict[str, Any]:
    return {
        "id": str(session.id),
        "device_id": session.device_id,
        "device_serial": session.device.serial_number,
        "state": session.state,
        "title": session.title,
        "notes": session.notes,
        "started_at_utc": session.started_at_utc.isoformat() if session.started_at_utc else None,
        "stopped_at_utc": session.stopped_at_utc.isoformat() if session.stopped_at_utc else None,
        "started_monotonic_us": session.started_monotonic_us,
        "stopped_monotonic_us": session.stopped_monotonic_us,
        "firmware_version": session.firmware_version,
        "batch_count": session.batch_count,
        "imu_sample_count": session.imu_sample_count,
        "gnss_sample_count": session.gnss_sample_count,
        "environment_sample_count": session.environment_sample_count,
        "first_monotonic_us": session.first_monotonic_us,
        "last_monotonic_us": session.last_monotonic_us,
        "effective_imu_rate_hz": session.effective_imu_rate_hz,
        "is_archived": session.is_archived,
        "archived_at": session.archived_at.isoformat() if session.archived_at else None,
        "created_at": session.created_at.isoformat(),
        "export_filters": {
            "stream": stream,
            "start_monotonic_us": start_monotonic_us,
            "end_monotonic_us": end_monotonic_us,
        },
    }


def stream_session_csv(
    *,
    session: RecordingSession,
    stream: str,
    start_monotonic_us: int | None = None,
    end_monotonic_us: int | None = None,
) -> tuple[str, Iterator[str]]:
    """Build a sanitized filename and constant-memory CSV row generator."""
    fields = STREAM_FIELDS[stream]
    serial = _safe_filename_part(session.device.serial_number)
    short_id = str(session.id)[:8]
    filename = f"motionnode_{serial}_{short_id}_{stream}.csv"
    qs = _filtered_stream_queryset(session, stream, start_monotonic_us, end_monotonic_us).values_list(*fields)

    def generate() -> Iterator[str]:
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(fields)
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)

        for row in qs.iterator(chunk_size=EXPORT_CHUNK_SIZE):
            writer.writerow([_serialize_csv_value(value) for value in row])
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate(0)

    return filename, generate()


def stream_session_json(
    *,
    session: RecordingSession,
    stream: str | None = None,
    start_monotonic_us: int | None = None,
    end_monotonic_us: int | None = None,
) -> tuple[str, Iterator[str]]:
    """Build a sanitized filename and incremental JSON generator for a session."""
    serial = _safe_filename_part(session.device.serial_number)
    short_id = str(session.id)[:8]
    filename = f"motionnode_{serial}_{short_id}.json"
    selected_streams = (stream,) if stream is not None else ("imu", "gnss", "environment")
    metadata = _build_session_metadata(
        session,
        stream=stream,
        start_monotonic_us=start_monotonic_us,
        end_monotonic_us=end_monotonic_us,
    )

    def generate() -> Iterator[str]:
        yield f'{{"session":{json.dumps(metadata)}'
        for stream_name in selected_streams:
            fields = STREAM_FIELDS[stream_name]
            qs = _filtered_stream_queryset(
                session, stream_name, start_monotonic_us, end_monotonic_us
            ).values_list(*fields)
            yield f',"{stream_name}":['
            first = True
            for row in qs.iterator(chunk_size=EXPORT_CHUNK_SIZE):
                record = {
                    field: _serialize_json_value(value) for field, value in zip(fields, row, strict=True)
                }
                prefix = "" if first else ","
                first = False
                yield f"{prefix}{json.dumps(record)}"
            yield "]"
        yield "}"

    return filename, generate()
