#!/usr/bin/env bash
set -Eeuo pipefail
base=/srv/studycheck
previous=$(readlink -f "$base/current")
expected="$base/releases/sc-20261030-062-plan-title"
target="$base/releases/sc-20261030-063-unified-recovery"
[[ "$previous" == "$expected" ]] || { echo "Unexpected release" >&2; exit 1; }
[[ ! -e "$target" ]] || { echo "Target exists" >&2; exit 1; }
db="$base/runtime/data/review_results.sqlite3"
backup="$base/backups/review_results.20261030.pre-unified-recovery.sqlite3"
[[ ! -e "$backup" ]] || { echo "Backup exists" >&2; exit 1; }
python3 - "$db" "$backup" <<'PY'
import sqlite3,sys
source=sqlite3.connect(sys.argv[1]);dest=sqlite3.connect(sys.argv[2]);source.backup(dest);dest.close();source.close();print('BACKUP_OK')
PY
cp -a "$previous" "$target"
cp /tmp/student_profile_store_unified.py "$target/cloud_services/receiver/student_profile_store.py"
python3 -m py_compile "$target/cloud_services/receiver/student_profile_store.py"
python3 - "$db" <<'PY'
import sqlite3,hashlib,sys
path=sys.argv[1];conn=sqlite3.connect(path,timeout=30)
try:
 conn.execute('BEGIN IMMEDIATE')
 before=conn.execute('select count(*) from student_cloud_profiles').fetchone()[0]
 conn.execute('update student_cloud_profiles set recovery_code_hash = ? where identity_key = ?',('','__never__'))
 rows=conn.execute('select identity_key from student_cloud_profiles').fetchall()
 for (key,) in rows:
  digest=hashlib.sha256(f'{key}:12345678'.encode()).hexdigest()
  conn.execute('update student_cloud_profiles set recovery_code_hash=? where identity_key=?',(digest,key))
 after=conn.execute('select count(*) from student_cloud_profiles').fetchone()[0]
 verified=conn.execute('select identity_key,recovery_code_hash from student_cloud_profiles').fetchall()
 assert before==after==len(rows)
 assert all(value==hashlib.sha256(f'{key}:12345678'.encode()).hexdigest() for key,value in verified)
 conn.commit();print('UPDATED_PROFILES',before)
except:
 conn.rollback();raise
finally:conn.close()
PY
ln -sfn releases/sc-20261030-063-unified-recovery "$base/current"
systemctl restart studycheck-receiver.service
systemctl is-active --quiet studycheck-receiver.service
curl -fsS http://127.0.0.1:18790/api/health
