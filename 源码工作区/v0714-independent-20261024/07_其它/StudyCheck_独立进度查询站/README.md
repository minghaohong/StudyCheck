# StudyCheck 独立个人进度查询站

学生仅用后台登记的“学校全称＋姓名”进入自己的进度页。站点与教师后台、公司官网分别运行，不共享页面、导航和登录会话；数据源以只读方式连接 StudyCheck 数据库。

## 本地启动

```powershell
$env:PROGRESS_PORTAL_REVIEW_DB='D:\path\review_results.sqlite3'
$env:PROGRESS_PORTAL_LINEAGE_FILE='D:\path\personal_episode_lineage.json'
$env:PROGRESS_PORTAL_SECRET_KEY='请替换为随机长字符串'
py manage.py runserver 127.0.0.1:8766
```

生产部署必须使用独立端口和独立域名/路径入口，并把数据库目录以只读权限挂载给此服务。
