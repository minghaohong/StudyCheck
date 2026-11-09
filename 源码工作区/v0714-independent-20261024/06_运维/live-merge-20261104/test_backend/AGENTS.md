# 后续开发说明

这份文件给继续维护本仓库的开发者和代码代理使用。修改前先阅读本文件、根目录 `README.md` 和 `homework_web/README.md`。

## 项目范围

`cloud_services` 是作业审查云端服务，包含三个相互独立的部分：

- `receiver/`：接收本地作业审查程序上传的 JSON，并写入评审数据库。
- `reporter/`：读取评审数据库，生成汇总图片并按配置推送企业微信。
- `homework_web/`：Django 网页，提供账号登录、学生和教师工作台、提交记录详情及 Django 管理后台。

`receiver`、`reporter` 和 `homework_web` 不要互相导入代码。它们通过共享的评审数据库交换数据。

## 当前网页边界

网页当前以只读方式查看评审结果：

- 学生按“学校 + 姓名”匹配自己的提交记录。
- 教师可以筛选并查看全部学校的提交记录。
- 学生可以查看每个作业学习日的最新提交记录和详情附件。
- 教师评分、教师评语、发布、删除、学生名单统计和导出暂未实现。
- 公共注册只能创建学生角色；教师账号由管理员在后台创建或修改身份资料。

不要在未确认需求前扩展上述业务范围。

## 重要目录和数据边界

本地仓库：

```text
D:\软件开发\cloud_services
```

网页源码：

```text
D:\软件开发\cloud_services\homework_web
```

评审数据库和提交照片属于运行数据，不应提交到 Git，也不应被源码更新覆盖：

```text
D:\软件开发\cloud_services\data\review_results.db
D:\软件开发\cloud_services\data\submission_files\
```

服务器运行目录：

```text
/opt/cloud_services/homework_web
/opt/cloud_services/data/review_results.db
/opt/cloud_services/data/submission_files/
```

服务器上的账号数据库、评审数据库、照片、`.venv`、`.env` 和日志都属于运行数据或配置。修改、删除、迁移或覆盖前必须先说明准确路径和影响。

## 本地开发和验证

进入网页目录后运行：

```powershell
cd D:\软件开发\cloud_services\homework_web
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test -v 2
```

当前基线测试为 35 个测试，提交前必须通过。若本地没有 `.venv`，先按 `homework_web/README.md` 创建环境并安装 `requirements.txt`。

本地启动网页：

```powershell
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

本地入口：

- 登录：`http://127.0.0.1:8000/login/`
- 学生注册：`http://127.0.0.1:8000/register/`
- 管理后台：`http://127.0.0.1:8000/admin/`
- 健康检查：`http://127.0.0.1:8000/health/`

## 服务器部署

当前公网网页入口为：

```text
http://8.138.190.193:8800/
```

服务器服务名：

```text
homework-web.service
homework-receiver.service
```

当前服务器 `/opt/cloud_services` 不是 Git 工作区。更新网页时，不要直接在该目录执行 `git pull`。使用临时目录克隆，再只复制网页源码：

```bash
cd /tmp
rm -rf /tmp/studycheck_cloud_update
git clone https://gitee.com/aishengbiancheng/studycheck_cloud.git studycheck_cloud_update
cp -a /tmp/studycheck_cloud_update/homework_web/. /opt/cloud_services/homework_web/
cd /opt/cloud_services/homework_web
chmod +x deploy/deploy.sh
sudo ./deploy/deploy.sh
```

这里的 `rm -rf` 只能用于明确的临时目录 `/tmp/studycheck_cloud_update`。`cp -a` 会覆盖网页源码中的同名文件，但不能用来删除服务器旧文件或覆盖数据库、照片和虚拟环境。

部署脚本会检查依赖、运行 Django 检查和迁移、收集静态文件、安装 systemd/Nginx 配置并重启网页服务。完成标志是看到：

```text
Homework web deployment completed.
```

部署后检查：

```bash
curl -sS http://127.0.0.1:8000/health/
curl -sS -H 'Host: 8.138.190.193' http://127.0.0.1:8800/health/
```

## Git 规则

- 默认分支是 `main`，远程仓库是 `https://gitee.com/aishengbiancheng/studycheck_cloud.git`。
- Git 提交信息必须使用中文，不允许使用英文提交信息。
- 提交前运行 `git diff --check`、Django 测试和 `git status`。
- 只提交源码和部署配置，不提交数据库、照片、密钥、`.venv`、`staticfiles` 或日志。
- 不要擅自修改版本号；桌面端当前版本保持 `0.1.5`。
- 不要回退或覆盖其他开发者尚未确认的改动。

## 修改原则

1. 先确认需求、影响文件和是否会覆盖已有文件。
2. 优先沿用 Django、现有模板、Tabler 静态资源和当前目录结构，不引入不必要的新框架。
3. 保持中文界面和中文提示。
4. 涉及评审数据库时默认只读；不要让网页写入、删除或修改 `review_results.db`。
5. 修改后先本地测试，再推送；部署服务器是独立步骤，不要把测试数据当正式数据。

