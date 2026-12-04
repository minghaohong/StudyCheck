import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('dashboard', '0019_library_claim'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='StudentDeadlineChange',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('assignment', '发布作业'), ('board', '今日看板')], max_length=16)),
                ('target_key', models.CharField(max_length=255)),
                ('school_name', models.CharField(max_length=120)),
                ('student_name', models.CharField(max_length=120)),
                ('old_deadline_at', models.DateTimeField(null=True)),
                ('new_deadline_at', models.DateTimeField(null=True)),
                ('reason', models.CharField(blank=True, max_length=240)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('operator', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('-created_at', '-id'),
            },
        ),
        migrations.CreateModel(
            name='StudentDeadline',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('assignment', '发布作业'), ('board', '今日看板')], max_length=16)),
                ('target_key', models.CharField(max_length=255)),
                ('school_name', models.CharField(max_length=120)),
                ('student_name', models.CharField(max_length=120)),
                ('deadline_at', models.DateTimeField(verbose_name='个人截止时间')),
                ('reason', models.CharField(blank=True, max_length=240, verbose_name='修改原因')),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('updated_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('kind', 'target_key', 'school_name', 'student_name'), name='unique_student_deadline')],
            },
        ),
    ]
