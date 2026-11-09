# StudyCheck 本地 staging 基线

该目录提供一个可先在 WSL/Linux 验证、随后迁移到腾讯云的隔离运行方案。不依赖 Docker，不修改系统服务，不接 GitHub。

## 隔离保证

- 默认仅监听 `127.0.0.1:18790`（receiver）和 `127.0.0.1:18800`（Web）。
- 账号库、评审库、附件、报告、虚拟环境、静态文件、日志和 PID 全部位于独立 runtime 目录。
- runtime 必须在源码目录之外；脚本拒绝 `/`、`/etc`、`/var/www`、`/opt` 等危险根路径。
- 不读取源码包内已有 `db.sqlite3`、`receiver/config.json` 或 `reporter/config.json`。
- reporter 不常驻，只允许 `--dry-run --skip-total-review`，不发送企业微信、不调用付费模型、不删除数据。

## 本地运行

```bash
cd cloud_services/ops/staging
chmod +x ./*.sh
./prepare.sh
./start.sh
./status.sh
./smoke-test.sh
./reporter-dry-run.sh
./stop.sh
```

私密配置首次由 `prepare.sh` 生成到本目录 `.env`，权限为 0600，已由项目 `.gitignore` 的 `.env` 规则排除。上传服务器时不要打包该文件，应在服务器重新生成秘密。

## 服务器迁移原则

服务器上为 StudyCheck 创建专属低权限账号和 `/srv/studycheck`。先把 release 解压到只读版本目录，再把 runtime 指向 `/srv/studycheck/data-staging` 等隔离目录。首次仍只绑定回环地址，通过 SSH 隧道验收；代理、公网、systemd 与 Hermes 接入均属于后续批准步骤。
