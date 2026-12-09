# DengCong OS V1.0：Docker Compose + SSH 隧道部署

适用：Linux 服务器、普通非 root 账户、有 Docker Engine（常规 rootful host network）及 Compose v2 插件、已有通过验收的 V1.0 和共享远程 PostgreSQL。未实际构建或运行镜像。不要用于公网直连，不要配置 ports、反向代理或修改应用回环安全检查。

## 1. 放置文件与准备配置

在服务器 clone 与本地验收一致的代码提交。将本包 Dockerfile、compose.yaml、.dockerignore 放到项目根目录，先检查是否已有同名文件，勿盲目覆盖。其余文件是参考文档。项目本身包含 pyproject.toml、uv.lock、.python-version、app/。Dockerfile 使用锁文件安装依赖；正式运维建议锁定 Python、uv 镜像 digest。

```bash
cd ~/dengcong-os
docker version
docker compose version
id -u  # 必须不是 0
umask 077
mkdir -p ~/.config/dengcong ~/.local/share/dengcong
chmod 700 ~/.config/dengcong ~/.local/share/dengcong
cat > .compose.env <<ENV
HOST_UID=$(id -u)
HOST_GID=$(id -g)
DENGCONG_CONFIG_DIR=$HOME/.config/dengcong
DENGCONG_REPO_DIR=$HOME/.local/share/dengcong/cognition.git
ENV
```

将 server.env.example 复制到 ~/.config/dengcong/server.env，编辑实际值，使用原数据库、模型和 SuperMew 配置。所有容器路径应为 Linux 容器路径；证书放 config/certs，连接串中的 sslrootcert 更新为 /config/certs/...。如果依赖服务在其他容器，host 网络不使用 Compose 服务名解析，需使用可从宿主机到达的安全地址。不要为连通性而关闭 TLS 校验。不要将真实口令放到镜像或 Git。

生成登录口令：`openssl rand -hex 32`（若已有 openssl），或者 `docker run --rm python:3.11-slim python -c 'import secrets; print(secrets.token_urlsafe(32))'`。在私密终端执行，保存到 server.env。`chmod 600 ~/.config/dengcong/server.env`。所有配置/认知文件由 HOST_UID/GID 账户持有。不要把 .compose.env 或备份提交到 Git。

## 2. 迁移私有 Git 仓库（Mac）

停止本地 Web、MCP 写入、发布、评估等写入者。执行 cognition doctor，应为 ok；在同一停写窗口备份远程 PostgreSQL（依现有 pg_dump/服务商备份方案），并记录备份 manifest。

```bash
cd ~/c4r_blog/github/dengcong-os
umask 077
uv run --locked --env-file .env python -m app.cognition.cli doctor
uv run --locked --env-file .env python -m app.web.cli backup-manifest > ~/dengcong-backup-manifest.json
tar -czf ~/dengcong-cognition.tar.gz -C ~/c4r_blog/github/dengcong-cognition-private .
shasum -a 256 ~/dengcong-cognition.tar.gz ~/dengcong-backup-manifest.json
scp ~/dengcong-cognition.tar.gz ~/dengcong-backup-manifest.json USER@SERVER:~/
```

确认实际私有仓库路径正确；若不同使用实际路径。服务器检查传输文件 SHA256，与 Mac 对照，再执行以下命令。目标必须不存在。若 mkdir 失败立即停止，不要在原仓库覆盖解包。

```bash
set -e
umask 077
mkdir -m 700 "$HOME/.local/share/dengcong/cognition.git"
tar -xzf "$HOME/dengcong-cognition.tar.gz" -C "$HOME/.local/share/dengcong/cognition.git"
chmod -R go-rwx "$HOME/.local/share/dengcong/cognition.git"
cp "$HOME/dengcong-backup-manifest.json" "$HOME/.config/dengcong/backup-manifest.json"
git --git-dir="$HOME/.local/share/dengcong/cognition.git" rev-parse --is-bare-repository
```

不要只复制 SKILL.md，不要重新 bootstrap。复用已有 DB 时，迁移后只允许服务器上的正式 Git 仓库继续发布。保留 Mac 旧仓库为离线备份。若 Git 与 DB 不一致，停止启动、核查；不要手动修改 ref 或数据库。

## 3. 构建、校验与启动（服务器）

```bash
cd ~/dengcong-os
docker compose --env-file .compose.env config -q
docker compose --env-file .compose.env build web
docker compose --env-file .compose.env run --rm --no-deps operator -m app.cognition.cli doctor
docker compose --env-file .compose.env run --rm --no-deps operator -m app.web.cli doctor
docker compose --env-file .compose.env run --rm --no-deps operator -m app.web.cli restore-verify --manifest /config/backup-manifest.json
```

只在 doctor 正常、restore-verify 返回 verified:true 时继续。已有本地 V1.0 初始化且共享同一 DB，不应重复迁移；若换 DB，先完整恢复配对备份。需要迁移时按官方 V1.0 文档显式执行并人工确认。确认宿主机 8765 没被其他服务占用。

```bash
docker compose --env-file .compose.env up -d web
docker compose --env-file .compose.env ps
docker compose --env-file .compose.env logs --tail=100 web
curl -fsS http://127.0.0.1:8765/health/live
ss -ltn 'sport = :8765'
```

必须只出现 127.0.0.1:8765，不应出现 0.0.0.0:8765 或 [::]:8765。health/live 仅为进程存活，不代表 DB、模型和知识库已验证。安全组/防火墙不开 8765，SSH 优先密钥认证。Docker 自动重启由 restart 策略实现，需 Docker 服务开机启动。

## 4. Mac SSH 转发

停止 Mac 上旧 Web，端口必须与服务端相同，浏览器 Host/Origin 需精确匹配。

```bash
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L 127.0.0.1:8765:127.0.0.1:8765 USER@SERVER
```

打开 http://127.0.0.1:8765 ，用新 token 登录，验证两种决策模式、记录、反馈、认知版本及评估报告。SSH 转发不是 HTTP 反向代理，不添加转发头。

## 5. 人工治理、运维

Web 容器的 Git 仓库只读，发布/导出/评估执行开关强制关闭；共享数据库仍能保存明确授权的决策和反馈。operator profile 默认不常驻；单次 CLI 可挂载可写认知仓库。只由本人通过 SSH 交互终端执行。以下为预览及例行查询：

```bash
docker compose --env-file .compose.env run --rm --no-deps operator -m app.cognition.cli versions
docker compose --env-file .compose.env run --rm --no-deps operator -m app.evolution.cli list
docker compose --env-file .compose.env run --rm --no-deps operator -m app.cognition.cli preview PROPOSAL_UUID
```

确实需要发布时，停写/检查 doctor 后用 `docker compose --env-file .compose.env run --rm --no-deps -e DENGCONG_ENABLE_PUBLICATION=1 operator -m app.cognition.cli publish PROPOSAL_UUID`，本人检查完整 diff 后确认，完成后 doctor 再启动 Web。审批仍走既有 evolution CLI，评估执行需单独开启两个 evaluation 开关。绝不能由 AI 自动执行审批或发布。operator 与 Web 同一数据库/主机账户，并非独立强权限边界；有 Docker/SSH 权限的人可读取或修改私人数据。

```bash
docker compose --env-file .compose.env stop web
docker compose --env-file .compose.env up -d web
docker compose --env-file .compose.env logs -f web
```

更新代码前审阅固定提交、备份 Git+数据库、记录旧镜像 ID，测试后 `docker compose --env-file .compose.env build web` 并 `up -d web`。不要自动执行数据库迁移；跨 schema 更新须使用项目文档。备份和恢复依 V1.0 说明，在停写窗口配对完成；勿用旧 Git 副本和新 DB 混搭。运行日志、健康检查不要输出 token 或连接串。

## 6. 局限

本配置基于当前仓库 V1.0 的本地 Web CLI、严格 Host/Origin 和 18 个 MCP 工具。未对实际服务器进行 Docker 构建和业务联调。host 网络失去网络命名空间隔离；其他本机进程可能访问回环端口，Web token 仍需保护。此方案不部署远程 MCP HTTP，也不支持域名公网访问；后续单独设计。服务器采用 rootless Docker、userns-remap、SELinux 或不同 CPU 架构时，需另外核对 host 网络与挂载权限。
