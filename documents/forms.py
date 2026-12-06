import os
from django import forms
from django.core.exceptions import ValidationError
from .models import AcademicDocument
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from .models import Profile

class UploadForm(forms.ModelForm):
    class Meta:
        model = AcademicDocument
        fields = [
            "title",
            "file",
            "student_first_name",
            "student_last_name",
            "student_id",
        ]
        labels = {
            "title": "Title",
            "file": "File",
            "student_first_name": "Student First Name",
            "student_last_name": "Student Last Name",
            "student_id": "Student ID",
        }

    # plain textarea, one subject per line: Subject - Grade
    grades_text = forms.CharField(
        required=False,
        label="Grades (optional, one per line)",
        widget=forms.Textarea(attrs={"rows": 6, "placeholder": "Math 101 - 1.5\nEnglish 101 - 1.75"}),
    )

    ALLOWED_FILES = {".pdf": b"%PDF", ".png": b"\x89PNG", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
    MAX_UPLOAD_MB = 4   # Vercel rejects request bodies over about 4.5 MB

    def clean_file(self):
        f = self.cleaned_data["file"]
        ext = os.path.splitext(f.name)[1].lower()
        if ext not in self.ALLOWED_FILES:
            raise ValidationError("Only PDF, PNG or JPG files are allowed.")
        if f.size > self.MAX_UPLOAD_MB * 1024 * 1024:
            raise ValidationError(f"File is too large. The maximum size is {self.MAX_UPLOAD_MB} MB.")
        head = f.read(8)
        f.seek(0)
        if not head.startswith(self.ALLOWED_FILES[ext]):
            raise ValidationError("The file contents do not match its extension.")
        return f


class VerifyForm(forms.Form):
    # CHANGED: both required, so a missing file gives a form error instead of a crash
    hash_value = forms.CharField(max_length=64, required=True, label="Document code (short code or full hash)")
    file = forms.FileField(required=True, label="Original file")

class RegisterForm(UserCreationForm):
    role = forms.ChoiceField(
        choices=Profile.Role.choices,
        widget=forms.Select(attrs={'id': 'role-select', 'required': True})
    )

    class Meta:
        model = User
        fields = ['username', 'password1', 'password2', 'role']