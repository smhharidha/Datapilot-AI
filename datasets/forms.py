from django import forms
from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.template.defaultfilters import filesizeformat


class DatasetUploadForm(forms.Form):
    name = forms.CharField(max_length=255, label="Dataset name")
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Description",
    )
    file = forms.FileField(
        label="Dataset file",
        validators=[
            FileExtensionValidator(
                allowed_extensions=["csv", "xlsx"],
                message="Upload a CSV (.csv) or Excel (.xlsx) file.",
            )
        ],
    )
    selected_worksheet = forms.CharField(required=False, max_length=255)

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise forms.ValidationError("Enter a name for this dataset.")
        return name

    def clean_file(self):
        uploaded_file = self.cleaned_data["file"]
        if uploaded_file.size > settings.DATASET_MAX_UPLOAD_SIZE:
            raise forms.ValidationError(
                "The selected file exceeds the {} upload limit.".format(
                    filesizeformat(settings.DATASET_MAX_UPLOAD_SIZE)
                )
            )
        return uploaded_file
