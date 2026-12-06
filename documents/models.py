import os
from django.db import models
from django.contrib.auth.models import User

class AcademicDocument(models.Model):
    title = models.CharField(max_length=256)
    document_type = models.CharField(max_length=256)
    description = models.TextField(blank=True)

    # NEW: list of {"subject": ..., "units": ..., "grade": ...}, typed in by the uploader
    grades = models.JSONField(default=list, blank=True)

    file = models.FileField(upload_to='documents/')
    hash_value = models.CharField(max_length=64, unique=True)
    # Easy-to-remember code made at upload (e.g. K7M29QXA). null=True so old
    # documents keep working until they get a code. editable=False keeps it
    # out of forms, so users can't choose or change it.
    short_code = models.CharField(max_length=8, unique=True, null=True, blank=True, editable=False)
    qr_code = models.ImageField(upload_to='qr_codes/', blank=True, null=True)

    student_first_name = models.CharField(max_length=64)
    student_last_name = models.CharField(max_length=64)
    student_id = models.CharField(max_length=32)

    issued_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    issued_at = models.DateTimeField(auto_now_add=True)

    class ChainStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        CONFIRMED = 'confirmed', 'Confirmed'
        FAILED = 'failed', 'Failed'

    chain_status = models.CharField(max_length=10, choices=ChainStatus.choices, default=ChainStatus.PENDING)
    chain_tx_hash = models.CharField(max_length=66, blank=True)
    chain_block_number = models.PositiveBigIntegerField(null=True, blank=True)

    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=255, blank=True)
    revoked_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='revoked_documents')

    @property
    def is_revoked(self):
        return self.revoked_at is not None

    @property
    def short_code_display(self):
        # K7M29QXA -> K7M2-9QXA. Only for display; the database stores it without the dash.
        return f"{self.short_code[:4]}-{self.short_code[4:]}" if self.short_code else ""

    @property
    def explorer_url(self):
        base = os.getenv("BLOCK_EXPLORER_TX_URL", "")
        return f"{base}{self.chain_tx_hash}" if base and self.chain_tx_hash else ""

    def __str__(self):
        return f"{self.title} ({self.student_id})"

class Profile(models.Model):
    class Role(models.TextChoices):
        UPLOADER = 'uploader', 'Document Uploader'
        VERIFIER = 'verifier', 'Document Verifier'

    user = models.OneToOneField(User, on_delete=models.CASCADE)
    role = models.CharField(max_length=20, choices=Role.choices)

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"


class ActivityLog(models.Model):
    class Action(models.TextChoices):
        UPLOAD = 'upload', 'Uploaded a document'
        RETRY = 'retry', 'Retried blockchain registration'
        REVOKE = 'revoke', 'Revoked a document'
        PRINT = 'print', 'Opened a print sheet'
        EXPORT = 'export', 'Exported documents to CSV'

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=20, choices=Action.choices)
    document = models.ForeignKey(AcademicDocument, on_delete=models.SET_NULL, null=True, blank=True, related_name='activity')
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user} - {self.get_action_display()}"


class Verification(models.Model):
    # One row for every verification a verifier runs. A verifier only sees their own rows.
    verifier = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='verifications')
    # null when the file/code matched no document (Forged, No record found)
    document = models.ForeignKey(AcademicDocument, on_delete=models.SET_NULL, null=True, blank=True, related_name='verifications')
    result = models.CharField(max_length=80)                  # the verdict shown to the verifier
    checked_hash = models.CharField(max_length=64, blank=True)  # SHA-256 of the file that was checked
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.verifier} - {self.result}"