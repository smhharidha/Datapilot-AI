from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("datasets/", include("datasets.urls")),
    path("dashboard/reports/", include("reports.urls")),
    path("", include("dashboard.urls")),
]
