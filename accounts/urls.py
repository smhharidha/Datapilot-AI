from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("register/", views.register, name="register"),
    path("login/", views.login, name="login"),
    path("logout/", views.logout, name="logout"),
    path("settings/", views.settings_workspace, name="settings"),
    path(
        "profile/photo/",
        views.profile_photo_file,
        name="profile_photo_file",
    ),
    path(
        "profile/photo/update/",
        views.update_profile_photo,
        name="update_profile_photo",
    ),
]
