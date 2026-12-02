from django.conf import settings
import json

from django.core import signing
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt

from .progress_reader import identity_exists, load_progress


@require_http_methods(["GET", "POST"])
def login_view(request):
    if request.session.get("portal_identity"):
        return redirect("dashboard")
    error = ""
    if request.method == "POST":
        school = " ".join(request.POST.get("school_name", "").strip().split())
        student = " ".join(request.POST.get("student_name", "").strip().split())
        if identity_exists(settings.PROGRESS_REVIEW_DB, settings.PROGRESS_LINEAGE_FILE, school, student):
            request.session.flush()
            request.session["portal_identity"] = {"school": school, "student": student}
            return redirect("dashboard")
        error = "学校或姓名未匹配到学习档案，请核对后台登记的完整名称。"
    return render(request, "login.html", {"error": error})


def logout_view(request):
    request.session.flush()
    return redirect("login")


def dashboard(request):
    identity = request.session.get("portal_identity")
    if not identity:
        return redirect("login")
    progress = load_progress(settings.PROGRESS_REVIEW_DB, settings.PROGRESS_LINEAGE_FILE, identity["school"], identity["student"], settings.PROGRESS_TEACHER_LINEAGE_MODULE)
    return render(request, "progress.html", {"progress": progress})


def health(request):
    return JsonResponse({"ok": True, "service": "studycheck-progress-portal"})


@csrf_exempt
@require_http_methods(["POST"])
def api_login(request):
    try:
        payload = json.loads(request.body or b"{}")
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "message": "请求格式错误"}, status=400)
    school = " ".join(str(payload.get("school_name", "")).strip().split())
    student = " ".join(str(payload.get("student_name", "")).strip().split())
    if not identity_exists(settings.PROGRESS_REVIEW_DB, settings.PROGRESS_LINEAGE_FILE, school, student):
        return JsonResponse({"ok": False, "message": "学校或姓名未匹配到学习档案"}, status=403)
    token = signing.dumps({"school": school, "student": student}, salt="progress-miniprogram", compress=True)
    return JsonResponse({"ok": True, "token": token, "student_name": student, "school_name": school})


@require_http_methods(["GET"])
def api_me(request):
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return JsonResponse({"ok": False, "message": "请先登录"}, status=401)
    try:
        identity = signing.loads(auth[7:], salt="progress-miniprogram", max_age=7 * 86400)
    except signing.BadSignature:
        return JsonResponse({"ok": False, "message": "登录已失效，请重新登录"}, status=401)
    data = load_progress(settings.PROGRESS_REVIEW_DB, settings.PROGRESS_LINEAGE_FILE, identity["school"], identity["student"], settings.PROGRESS_TEACHER_LINEAGE_MODULE)
    return JsonResponse({"ok": True, "progress": data}, json_dumps_params={"ensure_ascii": False})
