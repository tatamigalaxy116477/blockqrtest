# views.py - all views of BlockQR
#
# Flow of the system:
#   uploader uploads file -> SHA-256 hash -> hash saved in DB + QR code made
#   -> hash written to blockchain (smart contract)
#   verifier gives the code (short code or full hash) AND the file -> hash the
#   file again -> compare with the code and with the blockchain
#
# Only the hash goes on the chain, never the file itself.

# ---------------------------------------------------------------------------
# IMPORTS
# ---------------------------------------------------------------------------
import csv
import hashlib
import io
import os
import re
import secrets
from functools import wraps
from urllib.parse import urlencode

import qrcode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login, logout as auth_logout  # renamed so they don't clash with our own login/logout views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .blockchain_service import (
    BlockchainService, BlockchainError, register_document, is_valid_sha256,
)
from .forms import UploadForm, VerifyForm, RegisterForm
from .models import AcademicDocument, Profile, ActivityLog, Verification

DOCS_PER_PAGE = 15  # rows per page in the document list


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------

def log_action(user, action, doc=None, detail=""):
    # one row in the audit trail; [:255] matches the max_length of the field
    ActivityLog.objects.create(user=user, action=action, document=doc, detail=detail[:255])


def get_user_role(user):
    # role lives in Profile, not in User; no profile -> None
    try:
        return user.profile.role
    except Profile.DoesNotExist:
        return None


def role_required(role):
    # decorator factory: role_required('uploader') returns a decorator.
    # It sits UNDER @login_required so request.user is always a real user here.
    def decorator(view_func):
        @wraps(view_func)  # keeps the original function name/docs
        def _wrapped(request, *args, **kwargs):
            if get_user_role(request.user) != role:
                messages.error(request, "You don't have permission to access that page.")
                return redirect('dashboard')
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator


def file_hasher(django_file):
    # SHA-256 of the file. Same bytes -> same hash, one changed byte -> totally different hash.
    # That is what makes tampering detectable.
    h = hashlib.sha256()
    django_file.seek(0)                  # start from the beginning
    for chunk in django_file.chunks():   # chunks so big files don't fill memory
        h.update(chunk)
    django_file.seek(0)                  # rewind, otherwise Django would save an empty file
    return h.hexdigest()


SHORT_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L so people can't mix them up


def generate_short_code():
    # easy-to-remember code shown next to the 64-char hash (8 chars -> K7M2-9QXA when displayed).
    # secrets = cryptographically random, so codes can't be guessed in order.
    # Loop until the code is unused; unique=True on the model is the backup.
    while True:
        code = "".join(secrets.choice(SHORT_CODE_ALPHABET) for _ in range(8))
        if not AcademicDocument.objects.filter(short_code=code).exists():
            return code


def generate_qr_code(url, filename):
    # QR holds a URL to the public detail page, saved as qr_codes/<hash>.png.
    # It goes through Django's storage (not a local folder) so it also works on
    # Vercel, where the disk is temporary and files must go to cloud storage.
    name = f"qr_codes/{filename}.png"
    buffer = io.BytesIO()
    qrcode.make(url).save(buffer, format="PNG")
    if default_storage.exists(name):
        default_storage.delete(name)     # keep the exact name; the hash is unique anyway
    return default_storage.save(name, ContentFile(buffer.getvalue()))  # returns the stored path


def _csv_safe(value):
    # CSV injection guard: Excel runs cells starting with = + - @ as formulas.
    # A leading ' turns the cell into plain text.
    value = "" if value is None else str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


# "Subject - Grade": the LAST dash on the line splits subject from grade, so a subject
# that contains a dash (e.g. "Inter-Disciplinary Studies - 1.5") still works.
_GRADE_SPACED = re.compile(r"^(.*\S)\s+[-\u2013\u2014]\s+(\S+)$")   # "Math 101 - 1.5"
_GRADE_TIGHT = re.compile(r"^(.*\S)\s*[-\u2013\u2014]\s*([^\s\-\u2013\u2014]+)$")  # "Math 101-1.5"


def parse_grades(text):
    # turns "Math 101 - 1.5" lines into [{"subject": "Math 101", "grade": "1.5"}]
    # Lines that don't match this format are skipped.
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        m = _GRADE_SPACED.match(line) or _GRADE_TIGHT.match(line)
        if m:
            rows.append({"subject": m.group(1).strip()[:100], "grade": m.group(2)[:10]})
    return rows


# ---------------------------------------------------------------------------
# ACCOUNTS
# ---------------------------------------------------------------------------

def register(request):
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            # atomic = all or nothing, so we never get a user without a role
            with transaction.atomic():
                user = form.save()
                Profile.objects.create(user=user, role=form.cleaned_data['role'])
            messages.success(request, f'Account created for {user.username}!')
            return redirect('login')
    else:
        form = RegisterForm()
    return render(request, 'register.html', {'form': form})


def login(request):
    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)  # Django's built-in check of username + password
        if form.is_valid():
            auth_login(request, form.get_user())               # creates the session
            return redirect('dashboard')
        else:
            messages.error(request, 'Invalid username or password.')
    else:
        form = AuthenticationForm()
    return render(request, 'login.html', {'form': form})


@require_POST  # logout changes state, so POST only (a plain link or image tag can't log someone out)
def logout(request):
    auth_logout(request)
    messages.success(request, "You have been logged out.")
    return redirect('login')


# ---------------------------------------------------------------------------
# DASHBOARD
# ---------------------------------------------------------------------------

def build_dashboard_context(request, form=None, open_upload=False, result=None):
    # one function builds the data for both roles; also reused by upload()
    # when the pop-up form has errors
    role = get_user_role(request.user)
    context = {"role": role}

    if role == 'uploader':
        # uploader only sees documents they issued
        docs = AcademicDocument.objects.filter(issued_by=request.user).order_by('-issued_at')
        Status = AcademicDocument.ChainStatus
        context.update({
            "documents": docs[:10],  # latest 10 only
            "total": docs.count(),
            "confirmed": docs.filter(chain_status=Status.CONFIRMED).count(),
            "pending": docs.filter(chain_status=Status.PENDING).count(),
            "failed": docs.filter(chain_status=Status.FAILED).count(),
            "form": form or UploadForm(),   # reuse the bound form so errors stay visible
            "open_upload": open_upload,     # tells the template to reopen the pop-up
            "result": result,
        })

    elif role == 'verifier':
        # verifier sees everything, read-only
        docs = AcademicDocument.objects.order_by('-issued_at')
        confirmed = docs.filter(chain_status=AcademicDocument.ChainStatus.CONFIRMED).count()
        total = docs.count()
        context.update({
            # only THIS verifier's own history (never other verifiers' activity)
            "verifications": Verification.objects.filter(verifier=request.user).select_related('document')[:10],
            "my_total": Verification.objects.filter(verifier=request.user).count(),
            "total": total,
            "confirmed": confirmed,
            "unconfirmed": total - confirmed,
            # distinct uploaders = how many issuers exist
            "issuers": docs.exclude(issued_by=None).values('issued_by').distinct().count(),
        })
    return context


@login_required(login_url='login')
def dashboard_view(request):
    result = None
    # pop() reads AND deletes, so the result pop-up shows only once (not again on refresh)
    data = request.session.pop('upload_result', None)
    if data:
        doc = AcademicDocument.objects.filter(pk=data['pk']).first()
        if doc:
            result = {
                "doc": doc,
                "ok": data['ok'],
                "duplicate": data['duplicate'],
                "message": data['message'],
            }
    return render(request, "dashboard.html", build_dashboard_context(request, result=result))


# ---------------------------------------------------------------------------
# UPLOADER VIEWS
# ---------------------------------------------------------------------------

@login_required(login_url='login')
@role_required('uploader')
def upload(request):
    # no page of its own; the form is a pop-up on the dashboard
    if request.method != 'POST':
        return redirect('dashboard')

    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        # show the dashboard again with the errors, pop-up open
        return render(request, "dashboard.html",
                      build_dashboard_context(request, form=form, open_upload=True))

    instance = form.save(commit=False)       # build the object but don't hit the DB yet
    hashed_file = file_hasher(instance.file)

    # same file = same hash, so this blocks duplicate uploads
    existing = AcademicDocument.objects.filter(hash_value=hashed_file).first()
    if existing:
        request.session['upload_result'] = {
            "pk": existing.pk,
            "ok": True,
            "duplicate": True,
            "message": (
                "This document has already been uploaded"
                + (f" by {existing.issued_by.username}" if existing.issued_by else "")
                + f" on {existing.issued_at:%b %d, %Y}."
            ),
        }
        return redirect('dashboard')

    instance.grades = parse_grades(form.cleaned_data.get("grades_text", ""))
    instance.hash_value = hashed_file
    instance.issued_by = request.user        # set on the server so it can't be faked from the form
    instance.short_code = generate_short_code()   # the memorable code, made once at upload
    instance.save()

    # QR needs the hash for the URL, so it's made after the first save
    file_url = request.build_absolute_uri(reverse("file_detail", args=[hashed_file]))
    instance.qr_code = generate_qr_code(file_url, hashed_file)
    instance.save(update_fields=["qr_code"])  # only update this one column

    log_action(request.user, 'upload', instance, instance.title)

    # blockchain step is LAST on purpose: if the network is down the document
    # is still saved, and can be retried later
    ok, chain_message = register_document(instance)
    if not ok:
        chain_message += (
            " The document is saved; run "
            "'python manage.py register_pending' to retry."
        )

    # PRG pattern (Post-Redirect-Get): result goes in the session, then redirect,
    # so refreshing the page doesn't re-submit the upload
    request.session['upload_result'] = {
        "pk": instance.pk,
        "ok": ok,
        "duplicate": False,
        "message": chain_message,
    }
    return redirect('dashboard')


def _apply_filters(request, docs):
    # shared by the list page and the CSV export, so both show the same rows
    Status = AcademicDocument.ChainStatus
    q = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    date_from_raw = request.GET.get('date_from', '').strip()
    date_to_raw = request.GET.get('date_to', '').strip()

    # each word must match at least one field (AND between words, OR between fields),
    # so "maria santos" finds first name Maria + last name Santos
    for term in q.split():
        docs = docs.filter(
            Q(title__icontains=term)
            | Q(student_first_name__icontains=term)
            | Q(student_last_name__icontains=term)
            | Q(student_id__icontains=term)
        )

    # only accept real status values; anything else is ignored
    if status in Status.values:
        docs = docs.filter(chain_status=status)
    else:
        status = ""

    # parse_date returns None for bad input instead of crashing
    date_from = parse_date(date_from_raw) if date_from_raw else None
    date_to = parse_date(date_to_raw) if date_to_raw else None
    if date_from:
        docs = docs.filter(issued_at__date__gte=date_from)
    if date_to:
        docs = docs.filter(issued_at__date__lte=date_to)
    return docs, q, status, date_from, date_to


@login_required(login_url='login')
@role_required('uploader')
def all_documents(request):
    Status = AcademicDocument.ChainStatus
    mine = AcademicDocument.objects.filter(issued_by=request.user)
    docs = mine.order_by('-issued_at')

    docs, q, status, date_from, date_to = _apply_filters(request, docs)

    # get_page handles a bad or out-of-range page number safely
    page_obj = Paginator(docs, DOCS_PER_PAGE).get_page(request.GET.get('page'))

    # status tabs keep the current search and dates when clicked
    date_from_iso = date_from.isoformat() if date_from else ""
    date_to_iso = date_to.isoformat() if date_to else ""
    tabs = []
    for value, label in [("", "All")] + list(Status.choices):
        params_for_tab = {
            k: v for k, v in
            {"q": q, "status": value, "date_from": date_from_iso, "date_to": date_to_iso}.items()
            if v  # drop empty params so the URL stays clean
        }
        tabs.append({
            "label": label,
            "url": "?" + urlencode(params_for_tab) if params_for_tab else request.path,
            "active": status == value,
        })

    # querystring without "page" so Next/Previous links keep the filters
    params = request.GET.copy()
    params.pop('page', None)

    return render(request, "all_documents.html", {
        "role": get_user_role(request.user),
        "page_obj": page_obj,
        "tabs": tabs,
        "q": q,
        "status": status,
        "date_from": date_from_iso,
        "date_to": date_to_iso,
        "has_filters": bool(q or status or date_from or date_to),
        "querystring": params.urlencode(),
        "total_all": mine.count(),
    })


@login_required(login_url='login')
@role_required('uploader')
@require_POST
def retry_registration(request, hash_value):
    # issued_by=request.user means you can only retry your own documents (404 otherwise)
    doc = get_object_or_404(AcademicDocument, hash_value=hash_value, issued_by=request.user)

    if doc.chain_status == AcademicDocument.ChainStatus.CONFIRMED:
        messages.info(request, f'"{doc.title}" is already confirmed on the blockchain.')
    else:
        ok, message = register_document(doc)
        log_action(request.user, 'retry', doc, f"{doc.title}: {'ok' if ok else 'failed'}")
        if ok:
            messages.success(request, f'"{doc.title}": {message}')
        else:
            messages.error(request, f'"{doc.title}": {message}')

    # go back to the page the user came from, but only if the URL points to
    # our own site (prevents open-redirect attacks)
    next_url = request.POST.get('next', '')
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect('dashboard')


@login_required(login_url='login')
@role_required('uploader')
def revoke_document(request, hash_value):
    # a hash on the blockchain can't be deleted, so revoking is stored in the DB
    # and the verify view checks it
    doc = get_object_or_404(AcademicDocument, hash_value=hash_value, issued_by=request.user)

    if doc.is_revoked:
        messages.info(request, f'"{doc.title}" is already revoked.')
        return redirect('all_documents')

    error = ""
    if request.method == 'POST':
        reason = request.POST.get('reason', '').strip()
        if not reason:
            error = "Please give a reason. It is shown to anyone who verifies this document."
        else:
            doc.revoked_at, doc.revoked_by, doc.revoked_reason = timezone.now(), request.user, reason[:255]
            doc.save(update_fields=["revoked_at", "revoked_by", "revoked_reason"])
            log_action(request.user, 'revoke', doc, f"{doc.title}: {reason}")
            messages.success(request, f'"{doc.title}" was revoked.')
            return redirect('all_documents')
    return render(request, "revoke_confirm.html", {"doc": doc, "error": error})


@login_required(login_url='login')
@role_required('uploader')
def print_sheet(request, hash_value):
    doc = get_object_or_404(AcademicDocument, hash_value=hash_value, issued_by=request.user)
    log_action(request.user, 'print', doc, doc.title)
    verify_url = request.build_absolute_uri(reverse("file_detail", args=[doc.hash_value]))
    # ?fragment=1 -> only the inner body (for the pop-up), otherwise the full page
    template = "_print_sheet_body.html" if request.GET.get("fragment") else "print_sheet.html"
    return render(request, template, {"doc": doc, "verify_url": verify_url})


@login_required(login_url='login')
@role_required('uploader')
def export_csv(request):
    docs = AcademicDocument.objects.filter(issued_by=request.user).order_by('-issued_at')
    docs, *_ = _apply_filters(request, docs)   # keep only the first value, ignore the rest
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="documents-{timezone.now():%Y%m%d}.csv"'  # forces download
    response.write('\ufeff')  # BOM so Excel reads accents correctly
    w = csv.writer(response)  # the response object works like a file
    w.writerow(["Title", "Type", "Student first name", "Student last name", "Student ID",
                "Issued at", "Blockchain status", "Revoked", "Document hash", "Transaction hash"])
    for d in docs:
        w.writerow([_csv_safe(x) for x in (   # every cell goes through the injection guard
            d.title, d.document_type, d.student_first_name, d.student_last_name, d.student_id,
            f"{d.issued_at:%Y-%m-%d %H:%M}", d.get_chain_status_display(),
            "Yes" if d.is_revoked else "No", d.hash_value, d.chain_tx_hash)])
    log_action(request.user, 'export', detail=f"{docs.count()} documents")
    return response


@login_required(login_url='login')
@role_required('uploader')
def activity_log(request):
    # select_related joins the document in one query (avoids one query per row)
    entries = ActivityLog.objects.filter(user=request.user).select_related('document')
    return render(request, "activity.html", {"page_obj": Paginator(entries, 25).get_page(request.GET.get('page'))})


# ---------------------------------------------------------------------------
# PUBLIC VIEWS (no login, anyone with the link can open them)
# ---------------------------------------------------------------------------

def file_detail(request, hash_value):
    # page opened by the QR code; the hash in the URL is the lookup key.
    # Basic details are public. Grades are shown only to the issuer, or to
    # someone who enters the short code printed on the verification sheet.
    file = get_object_or_404(AcademicDocument, hash_value=hash_value)
    is_owner = request.user.is_authenticated and file.issued_by_id == request.user.id
    show_grades = is_owner
    code_error = ""

    if request.method == "POST" and not is_owner:
        ip = request.META.get("REMOTE_ADDR", "")
        # per document AND per visitor, so one person can't lock everyone else out
        key = f"detail_attempts_{file.pk}_{ip}"
        attempts = cache.get(key, 0)
        if attempts >= 5:
            code_error = "Too many attempts. Try again in 10 minutes."
        else:
            code = request.POST.get("code", "").upper().replace("-", "").replace(" ", "")
            # compare_digest = constant-time compare; bytes so non-ASCII input can't crash it
            if file.short_code and secrets.compare_digest(code.encode(), file.short_code.encode()):
                show_grades = True
            else:
                cache.set(key, attempts + 1, 600)
                code_error = "Wrong code."

    return render(request, "file_detail.html", {
        "file": file,
        "explorer_url": file.explorer_url,
        "show_grades": show_grades,
        "code_error": code_error,
        "is_owner": is_owner,
    })


def instructions(request):
    # static help page linked from the login screen
    return render(request, 'instructions.html')


# ---------------------------------------------------------------------------
# VERIFIER VIEW
# ---------------------------------------------------------------------------

@login_required(login_url='login')
@role_required('verifier')
def verify(request):
    # The verifier MUST give both the code (short code or full hash) and the file.
    # The code says which document it should be; the file proves it really is.
    # Results: Authentic / Forged / Not yet confirmed / No record / Revoked /
    # Network unreachable
    verify_form = VerifyForm()
    result = None
    matched_file = None
    chain = None
    checked_hash = ""   # hash of the uploaded file, saved in the history

    if request.method == 'POST':
        verify_form = VerifyForm(request.POST, request.FILES)
        # both fields are required in VerifyForm, so is_valid() fails if one is missing
        if verify_form.is_valid():
            raw = verify_form.cleaned_data["hash_value"].strip()
            typed = raw.lower()  # lower() because SHA-256 hex is compared as lowercase
            uploaded_file = verify_form.cleaned_data["file"]

            # the box accepts the full hash OR the short code.
            # Not a full hash -> treat it as a short code and translate it to the full hash.
            if not is_valid_sha256(typed):
                code = raw.upper().replace("-", "").replace(" ", "")   # "k7m2-9qxa" -> "K7M29QXA"
                doc = AcademicDocument.objects.filter(short_code=code).first()
                typed = doc.hash_value if doc else ""

            # still not a valid hash -> the code matched nothing
            if not is_valid_sha256(typed):
                result = "No record found"
            else:
                try:
                    service = BlockchainService()
                    new_hash = file_hasher(uploaded_file)   # hash the file the verifier uploaded
                    checked_hash = new_hash
                    info = service.lookup(new_hash)         # ask the smart contract if this hash exists
                    matched_file = AcademicDocument.objects.filter(hash_value=typed).first()

                    if typed != new_hash:
                        # the file is not the document the code points to
                        # (altered file, or a real file with the wrong code)
                        result = "Forged"
                    elif info["exists"]:
                        # file matches the code AND the hash is on the blockchain
                        result = "Authentic"
                        chain = {"hash": new_hash, **info}  # ** merges the lookup data into the dict
                    elif matched_file:
                        # file matches the DB record, but registration is pending/failed
                        result = "Record found, but not yet confirmed on the blockchain"
                    else:
                        # hash was never issued by this system
                        result = "Forged"

                except BlockchainError:
                    # network down is NOT a verdict, so never show "Forged" here
                    result = "Blockchain network unreachable. Please try again in a moment."

    # revoked wins over "Authentic": the hash stays on the chain forever,
    # so the DB flag is what marks it invalid
    if matched_file and matched_file.is_revoked and result == "Authentic":
        result = "Revoked"

    # Save this verification in the verifier's own history.
    # A form with errors (result is None) and a network failure are NOT verdicts, so they are not saved.
    if result and not result.startswith("Blockchain network unreachable"):
        Verification.objects.create(
            verifier=request.user,
            document=matched_file,          # None when nothing matched
            result=result[:80],
            checked_hash=checked_hash,
        )

    ctx = {
        "verify_form": verify_form,
        "result": result,
        "matched_file": matched_file,
        "chain": chain,
    }

    # AJAX request -> only the result fragment; normal request -> full page
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return render(request, "_verify_result.html", ctx)
    return render(request, "verify.html", ctx)


# ---------------------------------------------------------------------------
# BLOCKCHAIN STATUS (header indicator)
# ---------------------------------------------------------------------------

@login_required(login_url='login')
def chain_status(request):
    ok = cache.get('chain_ok')
    if ok is None:                  # not cached yet (or expired)
        try:
            BlockchainService()     # creating the service connects to the node
            ok = True
        except Exception:
            ok = False
        cache.set('chain_ok', ok, 60)   # cache 60 s so a slow node doesn't slow every page
    return JsonResponse({'ok': ok})