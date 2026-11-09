# 作业管理网页

这是 `cloud_services` 中独立的 Django 作业管理网页。当前阶段提供学生注册、登录、角色跳转、学生工作台、教师工作台、Codex 初评详情和 Django 管理后台，并以只读方式查看现有评审数据库。

## 环境

- Python 3.12 或更高版本
- Django 5.2.17
- WhiteNoise 6.12.0
- Tabler 1.4.0（已保存为本地静态资源）

## Windows 本地运行

```powershell
cd D:\软件开发\cloud_services\homework_web
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

本机只有 Python 3.14 时，将第一条命令中的 `-3.12` 改成 `-3.14` 即可。

打开：

- 登录：`http://127.0.0.1:8000/login/`
- 学生注册：`http://127.0.0.1:8000/register/`
- 管理后台：`http://127.0.0.1:8000/admin/`
- 健康检查：`http://127.0.0.1:8000/health/`

## Linux 云服务器部署

当前服务器部署目标是 `root@8.138.190.193`。由于测试阶段域名尚未备案，公网网页通过 `8800` 端口访问。SSH 登录后，在服务器执行：

```bash
cd /opt
git clone https://gitee.com/aishengbiancheng/studycheck_cloud.git cloud_services
cd /opt/cloud_services/homework_web
chmod +x deploy/deploy.sh
./deploy/deploy.sh
```

部署脚本会安装 Gunicorn、Nginx 和 Python 运行环境，创建 `/etc/homework-web.env`，迁移网页账号数据库，收集静态文件，启动 `homework-web.service`，并让 Nginx 在公网端口 `8800` 提供网页。脚本还会将同目录下 `reporter/config.json` 的 `delete_results_after_close` 设置为 `false`，保证已结束作业的历史评审结果不被删除。

首次创建管理员：

```bash
set -a
source /etc/homework-web.env
set +a
cd /opt/cloud_services/homework_web
sudo -u www-data .venv/bin/python manage.py createsuperuser
```

服务地址：

- 网页：`http://8.138.190.193:8800/`
- 登录：`http://8.138.190.193:8800/login/`
- 健康检查：`http://8.138.190.193:8800/health/`

测试阶段先使用公网 IP 和 HTTP `8800` 端口验证链路。域名完成备案后，再把公网入口调整到标准的 `80/443` 端口并配置 HTTPS。

## 创建管理员

```powershell
.\.venv\Scripts\python.exe manage.py createsuperuser
```

教师账号暂时由管理员后台创建。创建普通用户后，在“身份资料”中将角色改为“教师”。公开注册只能获得学生角色。

## 验证

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test -v 2
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
```

## 环境变量

开发环境可以使用默认值。部署前至少设置：

```powershell
$env:DJANGO_SECRET_KEY = "替换为随机长字符串"
$env:DJANGO_DEBUG = "false"
$env:DJANGO_ALLOWED_HOSTS = "你的服务器地址"
$env:REVIEW_DATABASE_PATH = "评审数据库的绝对路径"
```

生产环境还可以设置：

```text
DJANGO_DATABASE_PATH=/opt/cloud_services/data/homework_web.db
DJANGO_CSRF_TRUSTED_ORIGINS=http://8.138.190.193:8800
DJANGO_FORCE_HTTPS=false
```

`REVIEW_DATABASE_PATH` 必须指向服务器已有的 `review_results.db`。网页使用 SQLite 只读连接，不会创建、修改或删除评审记录；学生按学校和姓名同时精确匹配本人数据，教师可筛选查看全部学校的数据。

为了让已结束作业的历史记录继续可查，接收服务配置需要保留：

```text
delete_results_after_close=false
```

## 当前边界

项目不会修改或直接导入 `receiver`、`reporter` 和学生桌面端。本阶段不会读取提交照片，也不提供教师评分、教师评语、发布或删除功能。
