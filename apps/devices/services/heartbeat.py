from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.devices.models import Device, DeviceStatus


@transaction.atomic
def process_device_heartbeat(*, device: Device, payload: dict[str, Any]) -> DeviceStatus:
    """Persist device connectivity, acquisition, sync, and power diagnostics."""
    claimed_serial = payload.get("device_serial")
    if isinstance(claimed_serial, str) and claimed_serial.strip().upper() != device.serial_number:
        raise PermissionDenied("Device serial mismatch.")

    firmware_version = payload.get("firmware_version")
    if isinstance(firmware_version, str) and firmware_version.strip() != device.firmware_version:
        device.firmware_version = firmware_version.strip()
        device.save(update_fields=["firmware_version", "updated_at"])

    status_obj, _ = DeviceStatus.objects.select_for_update().get_or_create(device=device)
    status_obj.last_heartbeat_at = timezone.now()

    for field in (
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
    ):
        if field in payload:
            setattr(status_obj, field, payload[field])

    status_obj.save()
    return status_obj
