from typing import Any, cast
from uuid import UUID

from django.db.models import Q
from django.http import Http404, StreamingHttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import IsSuperAdmin
from apps.devices.authentication import DevicePrincipal, DeviceTokenAuthentication
from apps.devices.models import Device
from apps.devices.permissions import IsDevicePrincipal
from apps.devices.services.authorization import scope_devices_for_user
from apps.telemetry.models import EnvironmentalSample, GnssFix, ImuSample, QuarantinedBatch, RecordingSession
from apps.telemetry.serializers import (
    BulkSessionActionResponseSerializer,
    BulkSessionActionSerializer,
    DeviceSessionStartSerializer,
    DeviceSessionStopSerializer,
    EnvironmentalSampleSerializer,
    GnssFixSerializer,
    ImuSampleSerializer,
    QuarantinedBatchSerializer,
    RecordingSessionSerializer,
    RecordingSessionUpdateSerializer,
    SessionReadingsResponseSerializer,
    TelemetryBatchAckSerializer,
    TelemetryBatchUploadSerializer,
)
from apps.telemetry.services.authorization import (
    can_archive_session,
    can_edit_session_notes,
    can_view_quarantined_batches,
    scope_sessions_for_user,
)
from apps.telemetry.services.export import stream_session_csv, stream_session_json
from apps.telemetry.services.ingestion import ingest_telemetry_batch
from apps.telemetry.services.sessions import (
    archive_session,
    bulk_archive_or_unarchive_sessions,
    permanently_delete_session,
    start_or_reconcile_device_session,
    stop_device_session,
    unarchive_session,
    update_session_metadata,
)

DEFAULT_READINGS_LIMIT = 500
MAX_READINGS_LIMIT = 2000
MAX_DOWNSAMPLE_STRIDE = 1000
DEFAULT_SESSIONS_LIMIT = 100
MAX_SESSIONS_LIMIT = 500


def _get_scoped_device_or_404(user: User, device_id: int) -> Device:
    device = scope_devices_for_user(Device.objects.all(), user).filter(pk=device_id).first()
    if device is None:
        raise Http404("Device not found.")
    return device


def _get_scoped_session_or_404(user: User, session_id: UUID) -> RecordingSession:
    session = (
        scope_sessions_for_user(RecordingSession.objects.select_related("device"), user)
        .filter(pk=session_id)
        .first()
    )
    if session is None:
        raise Http404("Recording session not found.")
    return session


def _parse_int_query_param(
    request: Request,
    name: str,
    *,
    default: int | None = None,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int | None:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValidationError({name: [f"'{name}' must be an integer."]}) from exc
    if min_value is not None and value < min_value:
        raise ValidationError({name: [f"'{name}' must be >= {min_value}."]})
    if max_value is not None and value > max_value:
        raise ValidationError({name: [f"'{name}' must be <= {max_value}."]})
    return value


class DeviceSessionStartView(APIView):
    """Device-authenticated endpoint to start or reconcile a recording session UUID."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsDevicePrincipal]

    @extend_schema(
        request=DeviceSessionStartSerializer,
        responses={
            200: RecordingSessionSerializer,
            201: RecordingSessionSerializer,
            403: OpenApiResponse(description="Serial or session belongs to another device"),
            409: OpenApiResponse(description="Session is archived"),
        },
        tags=["Device Ingestion"],
    )
    def post(self, request: Request) -> Response:
        serializer = DeviceSessionStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        principal = cast(DevicePrincipal, request.user)
        claimed_serial = serializer.validated_data.get("device_serial")
        if (
            isinstance(claimed_serial, str)
            and claimed_serial.strip().upper() != principal.device.serial_number
        ):
            raise PermissionDenied("Device serial mismatch.")

        session, created = start_or_reconcile_device_session(
            device=principal.device,
            session_id=serializer.validated_data["session_id"],
            started_at_utc=serializer.validated_data.get("started_at_utc"),
            started_monotonic_us=serializer.validated_data.get("started_monotonic_us"),
            title=serializer.validated_data.get("title", ""),
            firmware_version=serializer.validated_data.get("firmware_version", ""),
            metadata=serializer.validated_data.get("metadata"),
        )
        http_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(RecordingSessionSerializer(session).data, status=http_status)


class DeviceSessionStopView(APIView):
    """Device-authenticated endpoint to close a recording session."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsDevicePrincipal]

    @extend_schema(
        request=DeviceSessionStopSerializer,
        responses={
            200: RecordingSessionSerializer,
            403: OpenApiResponse(description="Serial or session belongs to another device"),
            404: OpenApiResponse(description="Session not found"),
            409: OpenApiResponse(description="Session is archived"),
        },
        tags=["Device Ingestion"],
    )
    def post(self, request: Request, session_id: UUID) -> Response:
        serializer = DeviceSessionStopSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        principal = cast(DevicePrincipal, request.user)
        claimed_serial = serializer.validated_data.get("device_serial")
        if (
            isinstance(claimed_serial, str)
            and claimed_serial.strip().upper() != principal.device.serial_number
        ):
            raise PermissionDenied("Device serial mismatch.")

        session = stop_device_session(
            device=principal.device,
            session_id=session_id,
            stopped_at_utc=serializer.validated_data.get("stopped_at_utc"),
            stopped_monotonic_us=serializer.validated_data.get("stopped_monotonic_us"),
            fault_closed=serializer.validated_data.get("fault_closed", False),
        )
        return Response(RecordingSessionSerializer(session).data, status=status.HTTP_200_OK)


class DeviceTelemetryBatchView(APIView):
    """Device-authenticated idempotent telemetry batch ingestion endpoint."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsDevicePrincipal]
    throttle_scope = "device_telemetry"

    @extend_schema(
        request=TelemetryBatchUploadSerializer,
        responses={
            200: TelemetryBatchAckSerializer,
            201: TelemetryBatchAckSerializer,
            400: OpenApiResponse(description="Validation error or unsupported schema_version"),
            403: OpenApiResponse(description="Device serial or session ownership mismatch"),
            409: OpenApiResponse(description="Batch ID conflict or archived session"),
            413: OpenApiResponse(description="Batch payload exceeds size limit"),
        },
        tags=["Device Ingestion"],
    )
    def post(self, request: Request) -> Response:
        principal = cast(DevicePrincipal, request.user)
        raw_body_bytes = len(request.body)
        ack, is_duplicate = ingest_telemetry_batch(
            device=principal.device,
            raw_body_bytes=raw_body_bytes,
            raw_data=request.data,
        )
        http_status = status.HTTP_200_OK if is_duplicate else status.HTTP_201_CREATED
        return Response(TelemetryBatchAckSerializer(ack).data, status=http_status)


class DeviceSessionListView(APIView):
    """List recording sessions for an authorized device."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter(name="state", type=str, required=False),
            OpenApiParameter(name="include_archived", type=bool, required=False),
        ],
        responses={200: RecordingSessionSerializer(many=True)},
        tags=["Sessions"],
    )
    def get(self, request: Request, device_id: int) -> Response:
        user = cast(User, request.user)
        device = _get_scoped_device_or_404(user, device_id)
        qs = RecordingSession.objects.select_related("device").filter(device=device)

        state_filter = request.query_params.get("state")
        if state_filter:
            qs = qs.filter(state=state_filter)

        include_archived = request.query_params.get("include_archived", "").lower() in ("true", "1", "yes")
        if not include_archived:
            qs = qs.filter(archived_at__isnull=True)

        return Response(RecordingSessionSerializer(qs, many=True).data)


class SessionListView(APIView):
    """Cross-device historical session browser scoped by user authorization."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter(name="device_id", type=int, required=False),
            OpenApiParameter(
                name="state",
                type=str,
                required=False,
                enum=["open", "closed", "fault_closed"],
            ),
            OpenApiParameter(name="include_archived", type=bool, required=False),
            OpenApiParameter(name="archived_only", type=bool, required=False),
            OpenApiParameter(name="search", type=str, required=False),
            OpenApiParameter(name="limit", type=int, required=False),
        ],
        responses={200: RecordingSessionSerializer(many=True)},
        tags=["Sessions"],
    )
    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        qs = scope_sessions_for_user(RecordingSession.objects.select_related("device"), user)

        device_id = _parse_int_query_param(request, "device_id", min_value=1)
        if device_id is not None:
            qs = qs.filter(device_id=device_id)

        state_filter = request.query_params.get("state", "").strip().lower()
        if state_filter:
            if state_filter not in ("open", "closed", "fault_closed"):
                raise ValidationError({"state": ["Must be one of: open, closed, fault_closed."]})
            qs = qs.filter(state=state_filter)

        archived_only = request.query_params.get("archived_only", "").lower() in ("true", "1", "yes")
        include_archived = request.query_params.get("include_archived", "").lower() in ("true", "1", "yes")
        if archived_only:
            qs = qs.filter(archived_at__isnull=False)
        elif not include_archived:
            qs = qs.filter(archived_at__isnull=True)

        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(title__icontains=search)
                | Q(device__serial_number__icontains=search)
                | Q(device__name__icontains=search)
            )

        limit = (
            _parse_int_query_param(
                request,
                "limit",
                default=DEFAULT_SESSIONS_LIMIT,
                min_value=1,
                max_value=MAX_SESSIONS_LIMIT,
            )
            or DEFAULT_SESSIONS_LIMIT
        )
        return Response(RecordingSessionSerializer(qs[:limit], many=True).data)


class SessionDetailView(APIView):
    """Retrieve, update metadata, or permanently purge an authorized recording session."""

    permission_classes = [IsAuthenticated]

    def get_permissions(self) -> list[BasePermission]:
        if self.request.method == "DELETE":
            return [IsAuthenticated(), IsSuperAdmin()]
        return [IsAuthenticated()]

    @extend_schema(responses={200: RecordingSessionSerializer}, tags=["Sessions"])
    def get(self, request: Request, session_id: UUID) -> Response:
        user = cast(User, request.user)
        session = _get_scoped_session_or_404(user, session_id)
        return Response(RecordingSessionSerializer(session).data)

    @extend_schema(
        request=RecordingSessionUpdateSerializer,
        responses={200: RecordingSessionSerializer},
        tags=["Sessions"],
    )
    def patch(self, request: Request, session_id: UUID) -> Response:
        user = cast(User, request.user)
        session = _get_scoped_session_or_404(user, session_id)
        if not can_edit_session_notes(user, session):
            raise PermissionDenied("You do not have permission to edit this session.")
        serializer = RecordingSessionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = update_session_metadata(
            actor=user,
            session=session,
            data=serializer.validated_data,
            request=request,
        )
        return Response(RecordingSessionSerializer(updated).data)

    @extend_schema(
        responses={
            204: OpenApiResponse(description="Archived session permanently deleted"),
            403: OpenApiResponse(description="Superadmin role required"),
            404: OpenApiResponse(description="Session not found"),
            409: OpenApiResponse(description="Session must be archived before deletion"),
        },
        tags=["Sessions"],
    )
    def delete(self, request: Request, session_id: UUID) -> Response:
        user = cast(User, request.user)
        session = _get_scoped_session_or_404(user, session_id)
        permanently_delete_session(actor=user, session=session, request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class SessionBulkActionView(APIView):
    """Atomic bulk archive or restore endpoint for up to 100 recording sessions."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=BulkSessionActionSerializer,
        responses={
            200: BulkSessionActionResponseSerializer,
            403: OpenApiResponse(description="Caller lacks archive permission on one or more sessions"),
            404: OpenApiResponse(description="One or more sessions were not found in caller scope"),
        },
        tags=["Sessions"],
    )
    def post(self, request: Request) -> Response:
        serializer = BulkSessionActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = cast(User, request.user)
        action = cast(str, serializer.validated_data["action"])
        session_ids = cast(list[UUID], serializer.validated_data["session_ids"])
        updated = bulk_archive_or_unarchive_sessions(
            actor=user,
            session_ids=session_ids,
            action=action,
            request=request,
        )
        payload = {
            "action": action,
            "updated_count": len(updated),
            "sessions": updated,
        }
        return Response(BulkSessionActionResponseSerializer(payload).data, status=status.HTTP_200_OK)


class SessionExportView(APIView):
    """Stream unit-preserving CSV or JSON telemetry exports for a recording session."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="export_format",
                type=str,
                required=False,
                enum=["csv", "json"],
            ),
            OpenApiParameter(
                name="stream",
                type=str,
                required=False,
                enum=["imu", "gnss", "environment"],
            ),
            OpenApiParameter(name="start_monotonic_us", type=int, required=False),
            OpenApiParameter(name="end_monotonic_us", type=int, required=False),
        ],
        responses={
            200: OpenApiResponse(
                response=OpenApiTypes.BINARY,
                description="Streaming CSV or JSON telemetry export attachment",
            ),
            404: OpenApiResponse(description="Session not found"),
        },
        tags=["Sessions"],
    )
    def get(self, request: Request, session_id: UUID) -> StreamingHttpResponse:
        user = cast(User, request.user)
        session = _get_scoped_session_or_404(user, session_id)

        export_format = request.query_params.get("export_format", "csv").strip().lower()
        if export_format not in ("csv", "json"):
            raise ValidationError({"export_format": ["Must be one of: csv, json."]})

        raw_stream = request.query_params.get("stream", "").strip().lower()
        if raw_stream and raw_stream not in ("imu", "gnss", "environment"):
            raise ValidationError({"stream": ["Must be one of: imu, gnss, environment."]})

        start_mono = _parse_int_query_param(request, "start_monotonic_us", min_value=0)
        end_mono = _parse_int_query_param(request, "end_monotonic_us", min_value=0)
        if start_mono is not None and end_mono is not None and end_mono < start_mono:
            raise ValidationError({"end_monotonic_us": ["end_monotonic_us must be >= start_monotonic_us."]})

        if export_format == "csv":
            csv_stream = raw_stream or "imu"
            filename, chunks = stream_session_csv(
                session=session,
                stream=csv_stream,
                start_monotonic_us=start_mono,
                end_monotonic_us=end_mono,
            )
            content_type = "text/csv; charset=utf-8"
        else:
            json_stream = raw_stream or None
            filename, chunks = stream_session_json(
                session=session,
                stream=json_stream,
                start_monotonic_us=start_mono,
                end_monotonic_us=end_mono,
            )
            content_type = "application/json; charset=utf-8"

        response = StreamingHttpResponse(chunks, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class SessionReadingsView(APIView):
    """Query typed samples for a recording session by stream, sequence, time range, and stride."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="stream",
                type=str,
                required=False,
                enum=["imu", "gnss", "environment"],
            ),
            OpenApiParameter(name="since_sequence", type=int, required=False),
            OpenApiParameter(name="start_monotonic_us", type=int, required=False),
            OpenApiParameter(name="end_monotonic_us", type=int, required=False),
            OpenApiParameter(name="limit", type=int, required=False),
            OpenApiParameter(name="downsample_stride", type=int, required=False),
        ],
        responses={200: SessionReadingsResponseSerializer},
        tags=["Sessions"],
    )
    def get(self, request: Request, session_id: UUID) -> Response:
        user = cast(User, request.user)
        session = _get_scoped_session_or_404(user, session_id)

        stream = request.query_params.get("stream", "imu").strip().lower()
        if stream not in ("imu", "gnss", "environment"):
            raise ValidationError({"stream": ["Must be one of: imu, gnss, environment."]})

        since_sequence = _parse_int_query_param(request, "since_sequence", min_value=0)
        start_mono = _parse_int_query_param(request, "start_monotonic_us", min_value=0)
        end_mono = _parse_int_query_param(request, "end_monotonic_us", min_value=0)
        limit = (
            _parse_int_query_param(
                request,
                "limit",
                default=DEFAULT_READINGS_LIMIT,
                min_value=1,
                max_value=MAX_READINGS_LIMIT,
            )
            or DEFAULT_READINGS_LIMIT
        )
        stride = (
            _parse_int_query_param(
                request,
                "downsample_stride",
                default=1,
                min_value=1,
                max_value=MAX_DOWNSAMPLE_STRIDE,
            )
            or 1
        )

        if start_mono is not None and end_mono is not None and end_mono < start_mono:
            raise ValidationError({"end_monotonic_us": ["end_monotonic_us must be >= start_monotonic_us."]})

        payload: dict[str, Any] = {
            "session_id": session.id,
            "stream": stream,
            "downsample_stride": stride,
        }

        if stream == "imu":
            imu_qs = ImuSample.objects.filter(session=session)
            if since_sequence is not None:
                imu_qs = imu_qs.filter(sequence__gt=since_sequence)
            if start_mono is not None:
                imu_qs = imu_qs.filter(time_monotonic_us__gte=start_mono)
            if end_mono is not None:
                imu_qs = imu_qs.filter(time_monotonic_us__lte=end_mono)
            rows = (
                list(imu_qs.order_by("sequence")[: limit * stride : stride])
                if stride > 1
                else list(imu_qs.order_by("sequence")[:limit])
            )
            payload["count"] = len(rows)
            payload["next_sequence"] = rows[-1].sequence if rows else since_sequence
            payload["imu"] = ImuSampleSerializer(rows, many=True).data
        elif stream == "gnss":
            gnss_qs = GnssFix.objects.filter(session=session)
            if since_sequence is not None:
                gnss_qs = gnss_qs.filter(sequence__gt=since_sequence)
            if start_mono is not None:
                gnss_qs = gnss_qs.filter(time_monotonic_us__gte=start_mono)
            if end_mono is not None:
                gnss_qs = gnss_qs.filter(time_monotonic_us__lte=end_mono)
            rows_gnss = (
                list(gnss_qs.order_by("sequence")[: limit * stride : stride])
                if stride > 1
                else list(gnss_qs.order_by("sequence")[:limit])
            )
            payload["count"] = len(rows_gnss)
            payload["next_sequence"] = rows_gnss[-1].sequence if rows_gnss else since_sequence
            payload["gnss"] = GnssFixSerializer(rows_gnss, many=True).data
        else:
            env_qs = EnvironmentalSample.objects.filter(session=session)
            if since_sequence is not None:
                env_qs = env_qs.filter(sequence__gt=since_sequence)
            if start_mono is not None:
                env_qs = env_qs.filter(time_monotonic_us__gte=start_mono)
            if end_mono is not None:
                env_qs = env_qs.filter(time_monotonic_us__lte=end_mono)
            rows_env = (
                list(env_qs.order_by("sequence")[: limit * stride : stride])
                if stride > 1
                else list(env_qs.order_by("sequence")[:limit])
            )
            payload["count"] = len(rows_env)
            payload["next_sequence"] = rows_env[-1].sequence if rows_env else since_sequence
            payload["environment"] = EnvironmentalSampleSerializer(rows_env, many=True).data

        return Response(payload, status=status.HTTP_200_OK)


class SessionArchiveView(APIView):
    """Soft-archive a recording session (owner, manager grant, or superadmin)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: RecordingSessionSerializer}, tags=["Sessions"])
    def post(self, request: Request, session_id: UUID) -> Response:
        user = cast(User, request.user)
        session = _get_scoped_session_or_404(user, session_id)
        if not can_archive_session(user, session):
            raise PermissionDenied("You do not have permission to archive this session.")
        updated = archive_session(actor=user, session=session, request=request)
        return Response(RecordingSessionSerializer(updated).data)


class SessionUnarchiveView(APIView):
    """Restore a soft-archived recording session (owner, manager grant, or superadmin)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: RecordingSessionSerializer}, tags=["Sessions"])
    def post(self, request: Request, session_id: UUID) -> Response:
        user = cast(User, request.user)
        session = _get_scoped_session_or_404(user, session_id)
        if not can_archive_session(user, session):
            raise PermissionDenied("You do not have permission to restore this session.")
        updated = unarchive_session(actor=user, session=session, request=request)
        return Response(RecordingSessionSerializer(updated).data)


class DeviceQuarantinedBatchListView(APIView):
    """Inspect quarantined malformed/unsupported telemetry batches for diagnostics."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: QuarantinedBatchSerializer(many=True)}, tags=["Sessions"])
    def get(self, request: Request, device_id: int) -> Response:
        user = cast(User, request.user)
        device = _get_scoped_device_or_404(user, device_id)
        if not can_view_quarantined_batches(user, device):
            raise PermissionDenied("You do not have permission to view quarantined batches.")
        items = QuarantinedBatch.objects.filter(device=device)[:100]
        return Response(QuarantinedBatchSerializer(items, many=True).data)
