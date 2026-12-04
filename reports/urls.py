from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.report_workspace, name="workspace"),
    path("<int:report_id>/download/", views.download_report, name="download"),
    path("<int:report_id>/rename/", views.rename_report, name="rename"),
    path("<int:report_id>/regenerate/", views.regenerate_report, name="regenerate"),
    path("<int:report_id>/delete/", views.delete_report, name="delete"),
]
