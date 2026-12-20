from django.urls import path

from . import authored_views, file_views, views

urlpatterns = [
    path("", views.application_list, name="application-list"),
    path("applications/new/", views.application_create, name="application-create"),
    path("applications/<int:pk>/", views.application_detail, name="application-detail"),
    path("applications/<int:pk>/edit/", views.application_edit, name="application-edit"),
    path("applications/<int:pk>/status/", views.application_status, name="application-status"),
    path("applications/<int:pk>/notes/", views.application_note, name="application-note"),
    path("applications/<int:pk>/delete/", views.application_delete, name="application-delete"),
    path("applications/<int:pk>/follow-up/done/", views.follow_up_done, name="follow-up-done"),
    path(
        "applications/<int:pk>/follow-up/snooze/", views.follow_up_snooze, name="follow-up-snooze"
    ),
    path(
        "applications/<int:pk>/files/upload/",
        file_views.application_files_upload,
        name="application-files-upload",
    ),
    path(
        "applications/<int:pk>/files/attach/",
        file_views.application_files_attach,
        name="application-files-attach",
    ),
    path(
        "applications/<int:pk>/files/<int:document_pk>/remove/",
        file_views.application_file_remove,
        name="application-file-remove",
    ),
    path(
        "applications/<int:pk>/files/<int:document_pk>/sent/",
        file_views.application_file_sent,
        name="application-file-sent",
    ),
    path("follow-ups/", views.follow_up_list, name="follow-up-list"),
    path("summary/", views.weekly_summary, name="weekly-summary"),
    path("companies/", views.company_list, name="company-list"),
    path("companies/<int:pk>/", views.company_detail, name="company-detail"),
    path("companies/<int:pk>/edit/", views.company_edit, name="company-edit"),
    path("companies/<int:pk>/delete/", views.company_delete, name="company-delete"),
    path("documents/", views.document_list, name="document-list"),
    path("documents/upload/", views.document_upload, name="document-upload"),
    path("documents/<int:pk>/file/", views.document_download, name="document-download"),
    path("documents/<int:pk>/delete/", views.document_delete, name="document-delete"),
    path("written/", authored_views.authored_hub, name="authored-hub"),
    path("written/new/", authored_views.authored_create, name="authored-create"),
    path("written/style/", authored_views.authored_style_template, name="authored-style"),
    path("written/style/map/", authored_views.authored_style_map, name="authored-style-map"),
    path(
        "written/style/preview.pdf",
        authored_views.authored_style_preview,
        name="authored-style-preview",
    ),
    path("written/<int:pk>/", authored_views.authored_edit, name="authored-edit"),
    path("written/<int:pk>/delete/", authored_views.authored_delete, name="authored-delete"),
    path("written/<int:pk>/diff/", authored_views.authored_diff, name="authored-diff"),
    path(
        "written/<int:pk>/export.<str:fmt>",
        authored_views.authored_export,
        name="authored-export",
    ),
    path(
        "applications/<int:application_pk>/written/",
        authored_views.application_authored_list,
        name="application-authored-list",
    ),
    path(
        "applications/<int:application_pk>/written/copy/",
        authored_views.application_authored_copy,
        name="application-authored-copy",
    ),
    path(
        "applications/<int:application_pk>/written/<int:pk>/",
        authored_views.authored_application_edit,
        name="authored-application-edit",
    ),
    path(
        "applications/<int:application_pk>/written/<int:pk>/sent/",
        authored_views.authored_mark_sent,
        name="authored-mark-sent",
    ),
    path(
        "applications/<int:application_pk>/written/<int:pk>/delete/",
        authored_views.authored_application_delete,
        name="authored-application-delete",
    ),
    path("healthz", views.healthz, name="healthz"),
]
