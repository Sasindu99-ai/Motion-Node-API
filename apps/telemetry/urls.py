from django.urls import path

from .views import (
    DeviceQuarantinedBatchListView,
    DeviceSessionListView,
    SessionArchiveView,
    SessionBulkActionView,
    SessionDetailView,
    SessionExportView,
    SessionListView,
    SessionReadingsView,
    SessionUnarchiveView,
)

urlpatterns = [
    path("devices/<int:device_id>/sessions/", DeviceSessionListView.as_view(), name="device-session-list"),
    path(
        "devices/<int:device_id>/quarantined-batches/",
        DeviceQuarantinedBatchListView.as_view(),
        name="device-quarantined-batch-list",
    ),
    path("sessions/", SessionListView.as_view(), name="session-list"),
    path("sessions/bulk-action/", SessionBulkActionView.as_view(), name="session-bulk-action"),
    path("sessions/<uuid:session_id>/", SessionDetailView.as_view(), name="session-detail"),
    path("sessions/<uuid:session_id>/readings/", SessionReadingsView.as_view(), name="session-readings"),
    path("sessions/<uuid:session_id>/export/", SessionExportView.as_view(), name="session-export"),
    path("sessions/<uuid:session_id>/archive/", SessionArchiveView.as_view(), name="session-archive"),
    path("sessions/<uuid:session_id>/unarchive/", SessionUnarchiveView.as_view(), name="session-unarchive"),
]
