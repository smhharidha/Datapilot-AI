from django.urls import path

from . import assistant_views, cleaning_views, eda_views, views, visualization_views

app_name = "dashboard"

urlpatterns = [
    path("", views.home, name="home"),
    path("dashboard/", views.overview, name="overview"),
    path("dashboard/cleaning/", cleaning_views.cleaning_workspace, name="cleaning"),
    path(
        "dashboard/cleaning/download/<int:pk>/",
        cleaning_views.download_cleaned_dataset,
        name="cleaned_download",
    ),
    path(
        "dashboard/exploration/",
        eda_views.exploratory_analysis,
        name="exploration",
    ),
    path(
        "dashboard/visualizations/",
        visualization_views.visualization_workspace,
        name="visualizations",
    ),
    path(
        "dashboard/assistant/",
        assistant_views.assistant_workspace,
        name="assistant",
    ),
    path(
        "dashboard/assistant/message/<int:conversation_id>/",
        assistant_views.assistant_message,
        name="assistant_message",
    ),
]
