import sys, tempfile, sqlite3
from pathlib import Path
BASE = Path(r'D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端')
sys.path.insert(0, str(BASE / 'receiver'))
sys.path.insert(0, str(BASE / 'reporter'))
tmp = Path(tempfile.mkdtemp())
results = {}
import receiver_server
p1 = tmp / 'review_recv.db'
receiver_server.init_db(p1)
with sqlite3.connect(p1) as c:
    results['receiver'] = c.execute('PRAGMA journal_mode').fetchone()[0]
print('receiver init_db journal_mode =', results['receiver'])
try:
    import report_worker
    p2 = tmp / 'review_rep.db'
    report_worker.init_db(p2)
    with sqlite3.connect(p2) as c:
        results['reporter'] = c.execute('PRAGMA journal_mode').fetchone()[0]
    print('reporter init_db journal_mode =', results['reporter'])
except ImportError as e:
    print('report_worker import skipped:', e)
    results['reporter'] = 'SKIPPED'
ok = results.get('receiver') == 'wal' and results.get('reporter') == 'wal'
print('WAL_TEST', 'PASS' if ok else 'FAIL', results)
