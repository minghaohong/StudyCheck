import os,sys
sys.path.insert(0,'/srv/studycheck/current/cloud_services/homework_web')
os.environ.setdefault('DJANGO_SETTINGS_MODULE','homework_web.settings')
import django; django.setup()
from django.conf import settings
from dashboard import plan_store
from dashboard.models import Assignment
print('DB',settings.REVIEW_DATABASE_PATH)
for b in plan_store.list_batches(settings.REVIEW_DATABASE_PATH,limit=10): print('BATCH',b['batch_id'],repr(b['title']),b['status'])
for a in Assignment.objects.filter(title__startswith='【v0.9.15联调】').order_by('-pk')[:5]: print('ASSIGN',a.pk,repr(a.title),a.status)
