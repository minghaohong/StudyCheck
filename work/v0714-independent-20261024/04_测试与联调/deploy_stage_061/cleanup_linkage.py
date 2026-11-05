import os,sys
sys.path.insert(0,'/srv/studycheck/current/cloud_services/homework_web')
os.environ.setdefault('DJANGO_SETTINGS_MODULE','homework_web.settings')
import django;django.setup()
from django.contrib.auth import get_user_model
from dashboard.models import Assignment, StudentNotification
from dashboard import plan_store
from django.conf import settings
u=get_user_model().objects.filter(username='t1030_linkage').first()
if u:
  source=get_user_model().objects.get(username='t1030')
  Assignment.objects.filter(created_by=u).update(created_by=source)
  StudentNotification.objects.filter(created_by=u).update(created_by=source)
  u.delete();print('TEMP_USER_REMOVED')
for a in Assignment.objects.filter(title__startswith='【v0.9.15联调】'):
 print('ASSIGN',a.pk,a.status)
for b in plan_store.list_batches(settings.REVIEW_DATABASE_PATH,limit=50):
 if b['batch_id'] in {'pb_86b02247cc17','pb_883a58161288'}:
  print('PLAN',b['batch_id'],b['status'])
  if b['status']!='closed':plan_store.set_status(settings.REVIEW_DATABASE_PATH,batch_id=b['batch_id'],status='closed');print('CLOSED',b['batch_id'])

