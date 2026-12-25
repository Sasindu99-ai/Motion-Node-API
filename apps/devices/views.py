from typing import cast

from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import IsSuperAdmin
from apps.devices.authentication import DevicePrincipal, DeviceTokenAuthentication
from apps.devices.models import Device, DeviceAccess, DeviceModel, SensorType
from apps.devices.permissions import IsDevicePrincipal
from apps.devices.serializers import (
    CredentialIssuedResponseSerializer,
    CredentialRotateSerializer,
    DeviceAccessCreateSerializer,
    DeviceAccessSerializer,
    DeviceConfigResponseSerializer,
    DeviceCredentialSummarySerializer,
    DeviceHeartbeatSerializer,
    DeviceModelSerializer,
    DeviceModelUpdateSerializer,
    DeviceModelWriteSerializer,
    DeviceRegisterResponseSerializer,
    DeviceRegisterSerializer,
    DeviceSensorReadSerializer,
    DeviceSerializer,
    DeviceStatusSerializer,
    DeviceUpdateSerializer,
    SensorTypeSerializer,
)
from apps.devices.services.authorization import can_edit_device_metadata, scope_devices_for_user
from apps.devices.services.credentials import issue_device_credential, revoke_active_credential
from apps.devices.services.heartbeat import process_device_heartbeat
from apps.devices.services.registry import (
    create_access_grant,
    create_device_model,
    register_device,
    revoke_access_grant,
    update_device,
    update_device_model,
)


def _get_scoped_device_or_404(user: User, device_id: int) -> Device:
    qs = scope_devices_for_user(
        Device.objects.select_related("device_model", "owner", "status").prefetch_related(
            "installed_sensors__sensor_type"
        ),
        user,
    )
    device = qs.filter(pk=device_id).first()
    if device is None:
        raise Http404("Device not found.")
    return device


class SensorTypeListCreateView(APIView):
    """List canonical sensor types or add a new capability (superadmin write)."""

    def get_permissions(self) -> list[IsAuthenticated | IsSuperAdmin]:
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsSuperAdmin()]

    @extend_schema(responses={200: SensorTypeSerializer(many=True)}, tags=["Device Catalogue"])
    def get(self, request: Request) -> Response:
        return Response(SensorTypeSerializer(SensorType.objects.all(), many=True).data)

    @extend_schema(
        request=SensorTypeSerializer, responses={201: SensorTypeSerializer}, tags=["Device Catalogue"]
    )
    def post(self, request: Request) -> Response:
        serializer = SensorTypeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sensor = serializer.save()
        return Response(SensorTypeSerializer(sensor).data, status=status.HTTP_201_CREATED)


class SensorTypeDetailView(APIView):
    permission_classes = [IsSuperAdmin]

    @extend_schema(
        request=SensorTypeSerializer, responses={200: SensorTypeSerializer}, tags=["Device Catalogue"]
    )
    def patch(self, request: Request, sensor_id: int) -> Response:
        sensor = get_object_or_404(SensorType, pk=sensor_id)
        serializer = SensorTypeSerializer(sensor, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        sensor = serializer.save()
        return Response(SensorTypeSerializer(sensor).data)


class DeviceModelListCreateView(APIView):
    """List device models or register a new hardware model with capabilities."""

    def get_permissions(self) -> list[IsAuthenticated | IsSuperAdmin]:
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsSuperAdmin()]

    @extend_schema(responses={200: DeviceModelSerializer(many=True)}, tags=["Device Catalogue"])
    def get(self, request: Request) -> Response:
        models_qs = DeviceModel.objects.prefetch_related("capabilities__sensor_type")
        return Response(DeviceModelSerializer(models_qs, many=True).data)

    @extend_schema(
        request=DeviceModelWriteSerializer, responses={201: DeviceModelSerializer}, tags=["Device Catalogue"]
    )
    def post(self, request: Request) -> Response:
        serializer = DeviceModelWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        actor = cast(User, request.user)
        model = create_device_model(actor=actor, request=request, **serializer.validated_data)
        return Response(DeviceModelSerializer(model).data, status=status.HTTP_201_CREATED)


class DeviceModelDetailView(APIView):
    def get_permissions(self) -> list[IsAuthenticated | IsSuperAdmin]:
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsSuperAdmin()]

    @extend_schema(responses={200: DeviceModelSerializer}, tags=["Device Catalogue"])
    def get(self, request: Request, model_id: int) -> Response:
        model = get_object_or_404(
            DeviceModel.objects.prefetch_related("capabilities__sensor_type"), pk=model_id
        )
        return Response(DeviceModelSerializer(model).data)

    @extend_schema(
        request=DeviceModelUpdateSerializer, responses={200: DeviceModelSerializer}, tags=["Device Catalogue"]
    )
    def patch(self, request: Request, model_id: int) -> Response:
        model = get_object_or_404(DeviceModel, pk=model_id)
        serializer = DeviceModelUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        actor = cast(User, request.user)
        updated = update_device_model(
            actor=actor, device_model=model, data=serializer.validated_data, request=request
        )
        return Response(DeviceModelSerializer(updated).data)


class DeviceListCreateView(APIView):
    """List authorized devices or register a new device (superadmin only)."""

    def get_permissions(self) -> list[IsAuthenticated | IsSuperAdmin]:
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsSuperAdmin()]

    @extend_schema(responses={200: DeviceSerializer(many=True)}, tags=["Devices"])
    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        devices = scope_devices_for_user(
            Device.objects.select_related("device_model", "owner", "status").prefetch_related(
                "installed_sensors__sensor_type"
            ),
            user,
        )
        return Response(DeviceSerializer(devices, many=True).data)

    @extend_schema(
        request=DeviceRegisterSerializer,
        responses={201: DeviceRegisterResponseSerializer},
        tags=["Devices"],
    )
    def post(self, request: Request) -> Response:
        serializer = DeviceRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        actor = cast(User, request.user)
        device, raw_token = register_device(actor=actor, request=request, **serializer.validated_data)
        active_cred = device.credentials.filter(revoked_at__isnull=True).first()
        return Response(
            {
                "device": DeviceSerializer(device).data,
                "device_token": raw_token,
                "credential": DeviceCredentialSummarySerializer(active_cred).data,
            },
            status=status.HTTP_201_CREATED,
        )


class DeviceDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: DeviceSerializer}, tags=["Devices"])
    def get(self, request: Request, device_id: int) -> Response:
        user = cast(User, request.user)
        device = _get_scoped_device_or_404(user, device_id)
        return Response(DeviceSerializer(device).data)

    @extend_schema(request=DeviceUpdateSerializer, responses={200: DeviceSerializer}, tags=["Devices"])
    def patch(self, request: Request, device_id: int) -> Response:
        user = cast(User, request.user)
        device = _get_scoped_device_or_404(user, device_id)
        if not can_edit_device_metadata(user, device):
            raise PermissionDenied("You do not have permission to modify this device.")
        serializer = DeviceUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = update_device(actor=user, device=device, data=serializer.validated_data, request=request)
        return Response(DeviceSerializer(updated).data)


class DeviceCredentialRotateView(APIView):
    permission_classes = [IsSuperAdmin]

    @extend_schema(
        request=CredentialRotateSerializer,
        responses={201: CredentialIssuedResponseSerializer},
        tags=["Devices"],
    )
    def post(self, request: Request, device_id: int) -> Response:
        device = get_object_or_404(Device, pk=device_id)
        serializer = CredentialRotateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        actor = cast(User, request.user)
        cred, raw_token = issue_device_credential(
            device=device,
            actor=actor,
            label=serializer.validated_data.get("label", ""),
            request=request,
        )
        return Response(
            {
                "device_token": raw_token,
                "credential": DeviceCredentialSummarySerializer(cred).data,
            },
            status=status.HTTP_201_CREATED,
        )


class DeviceCredentialRevokeView(APIView):
    permission_classes = [IsSuperAdmin]

    @extend_schema(request=None, responses={204: None}, tags=["Devices"])
    def post(self, request: Request, device_id: int) -> Response:
        device = get_object_or_404(Device, pk=device_id)
        actor = cast(User, request.user)
        revoke_active_credential(device=device, actor=actor, request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class DeviceAccessListCreateView(APIView):
    permission_classes = [IsSuperAdmin]

    @extend_schema(responses={200: DeviceAccessSerializer(many=True)}, tags=["Devices"])
    def get(self, request: Request, device_id: int) -> Response:
        device = get_object_or_404(Device, pk=device_id)
        grants = device.access_grants.select_related("user", "group")
        return Response(DeviceAccessSerializer(grants, many=True).data)

    @extend_schema(
        request=DeviceAccessCreateSerializer, responses={201: DeviceAccessSerializer}, tags=["Devices"]
    )
    def post(self, request: Request, device_id: int) -> Response:
        device = get_object_or_404(Device, pk=device_id)
        serializer = DeviceAccessCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        actor = cast(User, request.user)
        grant = create_access_grant(actor=actor, device=device, request=request, **serializer.validated_data)
        return Response(DeviceAccessSerializer(grant).data, status=status.HTTP_201_CREATED)


class DeviceAccessDetailView(APIView):
    permission_classes = [IsSuperAdmin]

    @extend_schema(responses={204: None}, tags=["Devices"])
    def delete(self, request: Request, device_id: int, grant_id: int) -> Response:
        grant = get_object_or_404(DeviceAccess, pk=grant_id, device_id=device_id)
        actor = cast(User, request.user)
        revoke_access_grant(actor=actor, grant=grant, request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class DeviceHeartbeatView(APIView):
    """Device-authenticated heartbeat reporting independent acquisition, sync, and power state."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsDevicePrincipal]
    throttle_scope = "device_heartbeat"

    @extend_schema(
        request=DeviceHeartbeatSerializer,
        responses={200: DeviceStatusSerializer},
        tags=["Device Ingestion"],
    )
    def post(self, request: Request) -> Response:
        serializer = DeviceHeartbeatSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        principal = cast(DevicePrincipal, request.user)
        updated_status = process_device_heartbeat(device=principal.device, payload=serializer.validated_data)
        return Response(DeviceStatusSerializer(updated_status).data, status=status.HTTP_200_OK)


class DeviceConfigView(APIView):
    """Device-authenticated endpoint returning enabled sensors and heartbeat settings."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsDevicePrincipal]

    @extend_schema(responses={200: DeviceConfigResponseSerializer}, tags=["Device Ingestion"])
    def get(self, request: Request) -> Response:
        principal = cast(DevicePrincipal, request.user)
        device = principal.device
        sensors = device.installed_sensors.select_related("sensor_type").filter(is_enabled=True)
        return Response(
            {
                "device_serial": device.serial_number,
                "device_model": device.device_model.code,
                "heartbeat_interval_seconds": int(getattr(settings, "DEVICE_HEARTBEAT_INTERVAL_SECONDS", 15)),
                "sensors": DeviceSensorReadSerializer(sensors, many=True).data,
            },
            status=status.HTTP_200_OK,
        )
