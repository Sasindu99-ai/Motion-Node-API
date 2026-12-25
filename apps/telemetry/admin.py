from typing import TYPE_CHECKING

from django.contrib import admin

from .models import QuarantinedBatch, RecordingSession, TelemetryBatch

if TYPE_CHECKING:
    _RecordingSessionAdminBase = admin.ModelAdmin[RecordingSession]
    _TelemetryBatchAdminBase = admin.ModelAdmin[TelemetryBatch]
    _QuarantinedBatchAdminBase = admin.ModelAdmin[QuarantinedBatch]
else:
    _RecordingSessionAdminBase = admin.ModelAdmin
    _TelemetryBatchAdminBase = admin.ModelAdmin
    _QuarantinedBatchAdminBase = admin.ModelAdmin


@admin.register(RecordingSession)
class RecordingSessionAdmin(_RecordingSessionAdminBase):
    list_display = (
        "id",
        "device",
        "state",
        "batch_count",
        "imu_sample_count",
        "gnss_sample_count",
        "environment_sample_count",
        "archived_at",
    )
    list_filter = ("state", "archived_at")
    search_fields = ("id", "title", "device__serial_number")


@admin.register(TelemetryBatch)
class TelemetryBatchAdmin(_TelemetryBatchAdminBase):
    list_display = (
        "batch_id",
        "device",
        "session",
        "schema_version",
        "batch_sequence",
        "imu_count",
        "gnss_count",
        "environment_count",
        "received_at",
    )
    list_filter = ("schema_version",)
    readonly_fields = (
        "device",
        "session",
        "batch_id",
        "schema_version",
        "batch_sequence",
        "accepted_sequences",
        "raw_payload",
        "received_at",
    )


@admin.register(QuarantinedBatch)
class QuarantinedBatchAdmin(_QuarantinedBatchAdminBase):
    list_display = ("id", "device", "reason_code", "schema_version", "batch_id", "received_at")
    list_filter = ("reason_code", "schema_version")
    readonly_fields = (
        "device",
        "batch_id",
        "session_id",
        "schema_version",
        "reason_code",
        "error_detail",
        "raw_payload",
        "received_at",
    )
