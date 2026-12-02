from pathlib import Path

here = Path(__file__).resolve().parent
root = here.parents[1]
backend = root / '02_后端'

def read(path):
    return path.read_text(encoding='utf-8')

def write(name, value):
    (here / ('merged_' + name)).write_text(value, encoding='utf-8')

local_progress = read(backend / 'homework_web/dashboard/progress.py')
remote_progress = read(here / 'progress.py')
remote_grade = remote_progress[remote_progress.index('# ---------------------------------------------------------------------------\n# 个人逐集个人作业成绩跟踪'):]
local_progress = local_progress.replace('import re\n', 'import re\nimport statistics\nfrom datetime import datetime, timedelta, timezone\n', 1)
anchor = '    return render(request, "dashboard/homework_progress.html", {'
grade_block = remote_progress[remote_progress.index('    # 个人逐集作业成绩跟踪'):remote_progress.index(anchor)]
grade_block = grade_block.replace('except ReviewDataError as error:\n        grade_error = error.code', 'except ReviewDataError as grade_exc:\n        grade_error = grade_exc.code')
local_progress = local_progress.replace(anchor, grade_block + anchor, 1)
context_anchor = '        "payload": payload, "error": error, "is_admin": role == Profile.Role.ADMIN,\n'
local_progress = local_progress.replace(context_anchor, context_anchor + '        "grade_tracking": grade_tracking, "grade_error": grade_error,\n', 1)
write('progress.py', local_progress + '\n\n' + remote_grade)

urls = read(here / 'urls.py')
route_anchor = '    path("teacher/api/student-submissions", progress.student_submissions, name="teacher-api-student-submissions"),'
new_routes = '''    path("teacher/api/card-progress", progress.teacher_card_progress, name="teacher-api-card-progress"),
    path("teacher/card-progress/", progress.card_progress_page, name="teacher-card-progress"),
    path("teacher/card-progress.csv", progress.card_progress_csv, name="teacher-card-progress-csv"),
'''
assert route_anchor in urls
write('urls.py', urls.replace(route_anchor, new_routes + route_anchor, 1))

receiver = read(here / 'receiver_server.py')
receiver = receiver.replace('from student_profile_store import ProfileSyncError, bind_profile, init_profile_tables, save_snapshot, save_answer_windows', 'from student_profile_store import MAX_REQUEST_BYTES, ProfileSyncError, bind_profile, init_profile_tables, save_snapshot, save_answer_windows, save_avatar', 1)
receiver = receiver.replace('MAX_PROFILE_SYNC_BYTES = 32 * 1024 * 1024', 'MAX_PROFILE_SYNC_BYTES = MAX_REQUEST_BYTES', 1)
receiver = receiver.replace('if action not in {"bind", "sync", "sync-windows"}:', 'if action not in {"bind", "sync", "sync-windows", "avatar"}:', 1)
anchor = '                if action == "sync-windows":\n'
avatar = '''                if action == "avatar":
                    result = save_avatar(
                        self.server.config.database_path,
                        str(payload.get("student_name") or ""),
                        str(payload.get("school_name") or ""),
                        str(payload.get("recovery_code") or ""),
                        payload.get("avatar_data_url"),
                    )
                elif action == "sync-windows":
'''
assert anchor in receiver
write('receiver_server.py', receiver.replace(anchor, avatar, 1))
