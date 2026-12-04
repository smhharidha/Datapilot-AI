from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from services.analytics_api.assistant_schemas import AssistantStatusResponse

from .forms import MAX_PROFILE_PHOTO_SIZE
from .models import UserPreference

User = get_user_model()


class RegistrationTests(TestCase):
    def setUp(self):
        self.register_url = reverse("accounts:register")
        self.valid_data = {
            "full_name": "Avery Morgan",
            "username": "avery",
            "email": "avery@example.com",
            "password": "Rainy-Day!4821",
            "confirm_password": "Rainy-Day!4821",
        }

    def test_registration_creates_hashed_user_and_signs_them_in(self):
        response = self.client.post(self.register_url, self.valid_data)

        self.assertRedirects(response, reverse("dashboard:overview"))
        user = User.objects.get(username="avery")
        self.assertEqual(user.get_full_name(), "Avery Morgan")
        self.assertTrue(user.check_password(self.valid_data["password"]))
        self.assertNotEqual(user.password, self.valid_data["password"])
        self.assertIn("_auth_user_id", self.client.session)

    def test_duplicate_username_is_rejected_case_insensitively(self):
        User.objects.create_user(
            username="avery",
            email="existing@example.com",
            password="Rainy-Day!4821",
        )
        self.valid_data["username"] = "AVERY"

        response = self.client.post(self.register_url, self.valid_data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "username is already in use")
        self.assertEqual(User.objects.count(), 1)

    def test_duplicate_email_is_rejected_case_insensitively(self):
        User.objects.create_user(
            username="existing",
            email="avery@example.com",
            password="Rainy-Day!4821",
        )
        self.valid_data["email"] = "AVERY@EXAMPLE.COM"

        response = self.client.post(self.register_url, self.valid_data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "email already exists")
        self.assertEqual(User.objects.count(), 1)

    def test_password_confirmation_must_match(self):
        self.valid_data["confirm_password"] = "Not-the-same!4821"

        response = self.client.post(self.register_url, self.valid_data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "passwords do not match")
        self.assertFalse(User.objects.filter(username="avery").exists())

    def test_password_strength_is_validated(self):
        self.valid_data["password"] = "password"
        self.valid_data["confirm_password"] = "password"

        response = self.client.post(self.register_url, self.valid_data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This password is")
        self.assertFalse(User.objects.filter(username="avery").exists())


class LoginAndLogoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="avery",
            email="avery@example.com",
            first_name="Avery",
            last_name="Morgan",
            password="Rainy-Day!4821",
        )
        self.login_url = reverse("accounts:login")

    def test_login_with_username(self):
        response = self.client.post(
            self.login_url,
            {"identity": "avery", "password": "Rainy-Day!4821"},
        )

        self.assertRedirects(response, reverse("dashboard:overview"))
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_with_email(self):
        response = self.client.post(
            self.login_url,
            {"identity": "AVERY@EXAMPLE.COM", "password": "Rainy-Day!4821"},
        )

        self.assertRedirects(response, reverse("dashboard:overview"))
        self.assertIn("_auth_user_id", self.client.session)

    def test_invalid_login_credentials_are_rejected(self):
        response = self.client.post(
            self.login_url,
            {"identity": "avery", "password": "incorrect"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid username/email or password")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_private_dashboard_and_placeholder_redirect_to_login(self):
        for path in (
            reverse("dashboard:overview"),
            reverse("dashboard:assistant"),
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertRedirects(
                    response,
                    f"{self.login_url}?next={path}",
                )

    def test_get_cannot_log_out(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("accounts:logout"))

        self.assertEqual(response.status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)

    def test_logout_requires_csrf_and_uses_post(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        logout_url = reverse("accounts:logout")

        rejected = client.post(logout_url)
        self.assertEqual(rejected.status_code, 403)

        dashboard_response = client.get(reverse("dashboard:overview"))
        self.assertEqual(dashboard_response.status_code, 200)
        csrf_token = client.cookies["csrftoken"].value
        response = client.post(
            logout_url,
            HTTP_X_CSRFTOKEN=csrf_token,
        )

        self.assertRedirects(response, reverse("dashboard:home"))
        self.assertNotIn("_auth_user_id", client.session)


class SettingsWorkspaceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="settings_owner",
            email="settings@example.com",
            first_name="Avery",
            last_name="Morgan",
            password="Rainy-Day!4821",
        )
        self.client.force_login(self.user)
        self.url = reverse("accounts:settings")

    def _patch_service_status(self, configured=False):
        return (
            patch("dashboard.views.fastapi_is_connected", return_value=True),
            patch(
                "dashboard.assistant_service.get_assistant_status",
                return_value=AssistantStatusResponse(
                    configured=configured,
                    model="configured-model",
                ),
            ),
        )

    def test_settings_is_private_and_displays_owned_resource_counts(self):
        private_page = Client().get(self.url)
        self.assertEqual(private_page.status_code, 302)

        fastapi_patch, assistant_patch = self._patch_service_status()
        with fastapi_patch, assistant_patch:
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["resource_counts"]["datasets"], 0)
        self.assertEqual(response.context["resource_counts"]["cleaned_versions"], 0)
        self.assertContains(response, "Profile information")
        self.assertContains(response, "Account security")
        self.assertContains(response, "Application preferences")
        self.assertContains(response, "Test Connection")

    def test_profile_update_validates_email_and_is_self_service_only(self):
        response = self.client.post(
            self.url,
            {
                "action": "profile",
                "first_name": "Avery",
                "last_name": "Morgan",
                "email": "AVERY.NEW@example.com",
            },
        )

        self.assertRedirects(response, self.url)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "avery.new@example.com")
        self.assertEqual(User.objects.count(), 1)

    def test_duplicate_profile_email_is_rejected(self):
        User.objects.create_user(
            username="other",
            email="taken@example.com",
            password="Rainy-Day!4821",
        )

        response = self.client.post(
            self.url,
            {
                "action": "profile",
                "first_name": "Avery",
                "last_name": "Morgan",
                "email": "TAKEN@example.com",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "An account with this email already exists.")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "settings@example.com")

    def test_password_change_requires_current_password_and_keeps_session(self):
        invalid = self.client.post(
            self.url,
            {
                "action": "password",
                "old_password": "wrong",
                "new_password1": "Another-Secure!4862",
                "new_password2": "Another-Secure!4862",
            },
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertTrue(invalid.context["password_form"].has_error("old_password"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Rainy-Day!4821"))

        response = self.client.post(
            self.url,
            {
                "action": "password",
                "old_password": "Rainy-Day!4821",
                "new_password1": "Another-Secure!4862",
                "new_password2": "Another-Secure!4862",
            },
        )
        self.assertRedirects(response, self.url)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Another-Secure!4862"))
        self.assertIn("_auth_user_id", self.client.session)

    def test_preferences_persist_and_invalid_choices_are_rejected(self):
        preferences = {
            "action": "preferences",
            "default_dataset_version": UserPreference.DatasetVersion.ORIGINAL,
            "default_report_format": UserPreference.ReportFormat.EXCEL,
            "preferred_chart_type": UserPreference.ChartType.PIE,
            "date_format": UserPreference.DateFormat.EU,
            "number_format": UserPreference.NumberFormat.PLAIN,
        }
        response = self.client.post(self.url, preferences)
        self.assertRedirects(response, self.url)
        saved = UserPreference.objects.get(user=self.user)
        self.assertEqual(saved.default_dataset_version, "original")
        self.assertEqual(saved.default_report_format, "xlsx")
        self.assertEqual(saved.preferred_chart_type, "pie")
        self.assertEqual(saved.date_format, "eu")
        self.assertEqual(saved.number_format, "plain")

        preferences["preferred_chart_type"] = "run arbitrary code"
        response = self.client.post(self.url, preferences)
        self.assertEqual(response.status_code, 200)
        saved.refresh_from_db()
        self.assertEqual(saved.preferred_chart_type, "pie")

    def test_ai_test_action_uses_server_service_and_returns_user_message(self):
        fastapi_patch, assistant_patch = self._patch_service_status(configured=True)
        with (
            fastapi_patch,
            assistant_patch,
            patch(
                "dashboard.assistant_service.test_assistant_connection",
                return_value={
                    "status": "connected",
                    "model": "configured-model",
                    "message": "Groq connection verified successfully.",
                },
            ) as test_connection,
        ):
            response = self.client.post(self.url, {"action": "test_ai"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Groq connection verified successfully.")
        test_connection.assert_called_once_with()


class ProfilePhotoTests(TestCase):
    def setUp(self):
        self.temporary_media = TemporaryDirectory()
        self.addCleanup(self.temporary_media.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.temporary_media.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

        self.user = User.objects.create_user(
            username="profile_owner",
            email="profile@example.com",
            first_name="Avery",
            last_name="Morgan",
            password="Rainy-Day!4821",
        )
        self.other_user = User.objects.create_user(
            username="other_profile",
            email="other@example.com",
            first_name="Bailey",
            last_name="Stone",
            password="Rainy-Day!4821",
        )
        self.client.force_login(self.user)
        self.settings_url = reverse("accounts:settings")
        self.update_url = reverse("accounts:update_profile_photo")
        self.photo_url = reverse("accounts:profile_photo_file")

    @staticmethod
    def make_image_upload(image_format="PNG", name=None, content_type=None):
        image_bytes = BytesIO()
        Image.new("RGB", (8, 6), color=(96, 80, 190)).save(
            image_bytes,
            format=image_format,
        )
        image_bytes.seek(0)
        extension, default_type = {
            "JPEG": (".jpg", "image/jpeg"),
            "PNG": (".png", "image/png"),
            "WEBP": (".webp", "image/webp"),
        }[image_format]
        return SimpleUploadedFile(
            name or f"profile{extension}",
            image_bytes.read(),
            content_type=content_type or default_type,
        )

    def _get_settings(self, client=None):
        client = client or self.client
        with (
            patch("dashboard.views.fastapi_is_connected", return_value=True),
            patch(
                "dashboard.assistant_service.get_assistant_status",
                return_value=AssistantStatusResponse(
                    configured=False,
                    model="configured-model",
                ),
            ),
        ):
            return client.get(self.settings_url)

    def _upload(self, upload, client=None, **extra_data):
        client = client or self.client
        return client.post(
            self.update_url,
            {
                "action": "upload_photo",
                "photo": upload,
                "next": self.settings_url,
                **extra_data,
            },
        )

    def test_sidebar_uses_each_authenticated_users_name_and_initial(self):
        response = self._get_settings()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Avery Morgan")
        self.assertContains(
            response,
            'aria-label="Open profile options for Avery Morgan"',
        )
        self.assertNotContains(response, "Account profile")
        self.assertContains(response, "aria-hidden=\"true\">A</span>")

        other_client = Client()
        other_client.force_login(self.other_user)
        other_response = self._get_settings(other_client)
        self.assertContains(other_response, "Bailey Stone")
        self.assertContains(other_response, "aria-hidden=\"true\">B</span>")
        self.assertNotContains(other_response, "Avery Morgan")

    def test_upload_replacement_removal_and_login_persistence(self):
        first_upload = self.make_image_upload()
        response = self._upload(first_upload)
        self.assertRedirects(response, self.settings_url)
        preference = UserPreference.objects.get(user=self.user)
        first_name = preference.profile_photo.name
        first_path = Path(self.temporary_media.name) / first_name
        self.assertTrue(first_path.is_file())

        photo_response = self.client.get(self.photo_url)
        self.assertEqual(photo_response.status_code, 200)
        self.assertEqual(photo_response["Content-Type"], "image/png")
        self.assertEqual(photo_response["Cache-Control"], "private, no-store")
        self.assertEqual(photo_response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(
            b"".join(photo_response.streaming_content),
            first_upload.seek(0) or first_upload.read(),
        )
        photo_response.close()

        self.client.post(reverse("accounts:logout"))
        login_response = self.client.post(
            reverse("accounts:login"),
            {"identity": "profile_owner", "password": "Rainy-Day!4821"},
        )
        self.assertRedirects(login_response, reverse("dashboard:overview"))
        page = self._get_settings()
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.content.decode().count(f'src="{self.photo_url}"'), 3)

        replacement = self.make_image_upload(
            image_format="JPEG",
            name="replacement.jpeg",
        )
        self.assertRedirects(self._upload(replacement), self.settings_url)
        preference.refresh_from_db()
        replacement_name = preference.profile_photo.name
        replacement_path = Path(self.temporary_media.name) / replacement_name
        self.assertNotEqual(first_name, replacement_name)
        self.assertFalse(first_path.exists())
        self.assertTrue(replacement_path.is_file())

        removed = self.client.post(
            self.update_url,
            {
                "action": "remove_photo",
                "next": self.settings_url,
            },
        )
        self.assertRedirects(removed, self.settings_url)
        preference.refresh_from_db()
        self.assertFalse(preference.profile_photo)
        self.assertFalse(replacement_path.exists())
        self.assertEqual(self.client.get(self.photo_url).status_code, 404)
        fallback_page = self._get_settings()
        self.assertContains(fallback_page, "aria-hidden=\"true\">A</span>")
        self.assertNotContains(fallback_page, f'src="{self.photo_url}"')

    def test_upload_rejects_mismatched_format_content_and_oversized_files(self):
        mismatched = self.make_image_upload(
            image_format="PNG",
            name="portrait.jpg",
        )
        response = self._upload(mismatched)
        self.assertRedirects(response, self.settings_url)
        preference = UserPreference.objects.filter(user=self.user).first()
        self.assertTrue(preference is None or not preference.profile_photo)

        invalid_content = SimpleUploadedFile(
            "portrait.png",
            b"not an image",
            content_type="image/png",
        )
        response = self._upload(invalid_content)
        self.assertRedirects(response, self.settings_url)
        preference = UserPreference.objects.filter(user=self.user).first()
        self.assertTrue(preference is None or not preference.profile_photo)

        mismatched_mime = self.make_image_upload(content_type="image/jpeg")
        response = self._upload(mismatched_mime)
        self.assertRedirects(response, self.settings_url)
        preference = UserPreference.objects.filter(user=self.user).first()
        self.assertTrue(preference and preference.profile_photo)
        saved_photo_name = preference.profile_photo.name

        oversized = SimpleUploadedFile(
            "large.png",
            b"x" * (MAX_PROFILE_PHOTO_SIZE + 1),
            content_type="image/png",
        )
        response = self._upload(oversized)
        self.assertRedirects(response, self.settings_url)
        preference.refresh_from_db()
        self.assertEqual(preference.profile_photo.name, saved_photo_name)
        self.assertTrue(
            (Path(self.temporary_media.name) / saved_photo_name).is_file()
        )

    def test_photo_updates_are_authenticated_csrf_protected_and_user_scoped(self):
        unauthenticated = Client()
        response = unauthenticated.post(
            self.update_url,
            {
                "action": "upload_photo",
                "photo": self.make_image_upload(),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            unauthenticated.get(self.photo_url).status_code,
            302,
        )

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        response = self._get_settings(csrf_client)
        self.assertEqual(response.status_code, 200)
        rejected = csrf_client.post(
            self.update_url,
            {
                "action": "upload_photo",
                "photo": self.make_image_upload(),
            },
        )
        self.assertEqual(rejected.status_code, 403)

        self._upload(self.make_image_upload())
        other_client = Client()
        other_client.force_login(self.other_user)
        self.assertEqual(other_client.get(self.photo_url).status_code, 404)
        other_client.post(
            self.update_url,
            {
                "action": "upload_photo",
                "photo": self.make_image_upload(image_format="WEBP"),
                "user_id": self.user.pk,
            },
        )
        owner_preference = UserPreference.objects.get(user=self.user)
        other_preference = UserPreference.objects.get(user=self.other_user)
        self.assertNotEqual(
            owner_preference.profile_photo.name,
            other_preference.profile_photo.name,
        )
        served_photo = self.client.get(self.photo_url)
        self.assertEqual(served_photo.status_code, 200)
        served_photo.close()
