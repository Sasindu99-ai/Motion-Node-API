from django.urls import path

from .views import (
    DeviceAccessDetailView,
    DeviceAccessListCreateView,
    DeviceCredentialRevokeView,
    DeviceCredentialRotateView,
    DeviceDetailView,
    DeviceListCreateView,
    DeviceModelDetailView,
    DeviceModelListCreateView,
    SensorTypeDetailView,
    SensorTypeListCreateView,
)

urlpatterns = [
    path("sensor-types/", SensorTypeListCreateView.as_view(), name="sensor-type-list-create"),
    path("sensor-types/<int:sensor_id>/", SensorTypeDetailView.as_view(), name="sensor-type-detail"),
    path("device-models/", DeviceModelListCreateView.as_view(), name="device-model-list-create"),
    path("device-models/<int:model_id>/", DeviceModelDetailView.as_view(), name="device-model-detail"),
    path("devices/", DeviceListCreateView.as_view(), name="device-list-create"),
    path("devices/<int:device_id>/", DeviceDetailView.as_view(), name="device-detail"),
    path(
        "devices/<int:device_id>/credentials/rotate/",
        DeviceCredentialRotateView.as_view(),
        name="device-credential-rotate",
    ),
    path(
        "devices/<int:device_id>/credentials/revoke/",
        DeviceCredentialRevokeView.as_view(),
        name="device-credential-revoke",
    ),
    path(
        "devices/<int:device_id>/access-grants/",
        DeviceAccessListCreateView.as_view(),
        name="device-access-list",
    ),
    path(
        "devices/<int:device_id>/access-grants/<int:grant_id>/",
        DeviceAccessDetailView.as_view(),
        name="device-access-detail",
    ),
]
