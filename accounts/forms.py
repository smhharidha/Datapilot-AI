from pathlib import PurePath

from django import forms
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import ModelForm

from .models import UserPreference

User = get_user_model()
MAX_PROFILE_PHOTO_SIZE = 5 * 1024 * 1024
PROFILE_PHOTO_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}


class RegistrationForm(forms.Form):
    full_name = forms.CharField(max_length=150, label="Full name")
    username = forms.CharField(
        max_length=150,
        validators=[UnicodeUsernameValidator()],
    )
    email = forms.EmailField(label="Email address")
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput,
    )
    confirm_password = forms.CharField(
        label="Confirm password",
        strip=False,
        widget=forms.PasswordInput,
    )

    def clean_full_name(self):
        full_name = " ".join(self.cleaned_data["full_name"].split())
        if not full_name:
            raise ValidationError("Enter your full name.")
        return full_name

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("That username is already in use.")
        return username

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email already exists.")
        return email

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        confirm_password = cleaned_data.get("confirm_password")
        if password and confirm_password and password != confirm_password:
            self.add_error("confirm_password", "The passwords do not match.")

        identity_fields_are_valid = not any(
            self.errors.get(field)
            for field in ("full_name", "username", "email")
        )
        if password and identity_fields_are_valid:
            full_name = cleaned_data.get("full_name", "")
            first_name, _, last_name = full_name.partition(" ")
            user = User(
                username=cleaned_data.get("username", ""),
                email=cleaned_data.get("email", ""),
                first_name=first_name,
                last_name=last_name,
            )
            try:
                validate_password(password, user=user)
            except ValidationError as error:
                self.add_error("password", error)
        return cleaned_data

    @transaction.atomic
    def save(self):
        full_name = self.cleaned_data["full_name"]
        first_name, _, last_name = full_name.partition(" ")
        user = User.objects.create_user(
            username=self.cleaned_data["username"],
            email=self.cleaned_data["email"],
            first_name=first_name,
            last_name=last_name,
            password=self.cleaned_data["password"],
        )
        return user


class LoginForm(forms.Form):
    identity = forms.CharField(label="Username or email address")
    password = forms.CharField(strip=False, widget=forms.PasswordInput)

    def __init__(self, *args, request=None, **kwargs):
        self.request = request
        self.user_cache = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned_data = super().clean()
        identity = cleaned_data.get("identity", "").strip()
        password = cleaned_data.get("password")
        if not identity or not password:
            return cleaned_data

        username = identity
        if "@" in identity:
            email_user = User.objects.filter(email__iexact=identity).first()
            if email_user is not None:
                username = email_user.get_username()

        self.user_cache = authenticate(
            request=self.request,
            username=username,
            password=password,
        )
        if self.user_cache is None:
            raise ValidationError("Invalid username/email or password.")
        return cleaned_data

    def get_user(self):
        return self.user_cache


class ProfileUpdateForm(ModelForm):
    email = forms.EmailField(label="Email address", required=True)

    class Meta:
        model = User
        fields = ("first_name", "last_name", "email")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if (
            User.objects.filter(email__iexact=email)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise ValidationError("An account with this email already exists.")
        return email


class LimitedImageField(forms.ImageField):
    def to_python(self, data):
        if data and data.size > MAX_PROFILE_PHOTO_SIZE:
            raise ValidationError("Profile photos must be 5 MB or smaller.")
        return super().to_python(data)


class ProfilePhotoForm(forms.Form):
    photo = LimitedImageField(
        label="Profile photo",
        help_text="JPG, JPEG, PNG, or WebP. Maximum file size: 5 MB.",
    )

    def clean_photo(self):
        photo = self.cleaned_data["photo"]
        extension = PurePath(photo.name).suffix.casefold()
        expected_format = PROFILE_PHOTO_FORMATS.get(extension)
        if expected_format is None:
            raise ValidationError(
                "Choose a JPG, JPEG, PNG, or WebP image."
            )
        image = getattr(photo, "image", None)
        if image is None or image.format != expected_format:
            raise ValidationError(
                "The image contents do not match the selected file type."
            )
        return photo


class UserPreferenceForm(ModelForm):
    class Meta:
        model = UserPreference
        fields = (
            "default_dataset_version",
            "default_report_format",
            "preferred_chart_type",
            "date_format",
            "number_format",
        )
