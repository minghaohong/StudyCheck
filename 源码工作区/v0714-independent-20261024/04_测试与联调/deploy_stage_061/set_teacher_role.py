import os,sys
sys.path.insert(0,'/srv/studycheck/current/cloud_services/homework_web')
os.environ.setdefault('DJANGO_SETTINGS_MODULE','homework_web.settings')
import django; django.setup()
from django.contrib.auth import get_user_model
from accounts.models import Profile
u=get_user_model().objects.get(username='t1030_linkage')
p=u.profile;p.role=Profile.Role.TEACHER;p.save(update_fields=['role'])
print('TEMP_TEACHER_ROLE_READY')
