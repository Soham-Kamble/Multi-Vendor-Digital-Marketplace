from pathlib import PurePosixPath
from zipfile import is_zipfile

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import Product


def validate_listing_image(image):
    if image.size > 5 * 1024 * 1024:
        raise forms.ValidationError("Use an image that is 5 MB or smaller.")
    if image.image.format not in {"JPEG", "PNG"}:
        raise forms.ValidationError("Use a JPEG or PNG image.")


class ProductForm(forms.ModelForm):
    image = forms.ImageField(required=False, validators=[validate_listing_image])
    download = forms.FileField(
        label="Downloadable product",
        required=False,
        help_text="Optional PDF or ZIP, up to 25 MB. Existing orders keep their original file.",
        widget=forms.FileInput(attrs={"accept": ".pdf,.zip"}),
    )

    class Meta:
        model = Product
        fields = ["name", "description", "price", "image"]

    def clean_download(self):
        upload = self.cleaned_data.get("download")
        if not upload:
            return None
        if upload.size > 25 * 1024 * 1024:
            raise forms.ValidationError("Use a file that is 25 MB or smaller.")
        extension = PurePosixPath(upload.name).suffix.lower()
        header = upload.read(5)
        upload.seek(0)
        valid_pdf = extension == ".pdf" and header == b"%PDF-"
        valid_zip = extension == ".zip" and header[:4] in (b"PK\x03\x04", b"PK\x05\x06") and is_zipfile(upload)
        upload.seek(0)
        if not (valid_pdf or valid_zip):
            raise forms.ValidationError("Upload a PDF or ZIP file.")
        return upload


class UserRegistrationForm(UserCreationForm):
    email = forms.EmailField(required=True)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["username", "email"]
