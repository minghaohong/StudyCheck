import os,sys
sys.path.insert(0,'/srv/studycheck/current/cloud_services/homework_web')
os.environ.setdefault('DJANGO_SETTINGS_MODULE','homework_web.settings')
import django; django.setup()
from django.contrib.auth import get_user_model
User=get_user_model()
source=User.objects.get(username='t1030')
name='t1030_linkage'
if User.objects.filter(username=name).exists(): raise RuntimeError('Temporary account exists')
user=User.objects.create_user(username=name,password='TemporaryLinkage20261030!',is_staff=source.is_staff,is_superuser=source.is_superuser,is_active=True)
user.groups.set(source.groups.all()); user.user_permissions.set(source.user_permissions.all())
print('TEMP_TEACHER_CREATED')
