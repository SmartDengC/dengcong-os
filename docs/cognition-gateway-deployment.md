# Cognition Gateway 部署手册

这次部署的公网入口是 `https://ai.vdcc.cn/mcp`。Caddy 负责 HTTPS，反代到同一台服务器的 `127.0.0.1:8766`。Gateway 由 `dengcong-context.service` 常驻，只允许持有效 Bearer 令牌的客户端读取认知。

以下步骤以 Linux 服务用户 `ubuntu` 和代码目录 `/home/ubuntu/github/dengcong-os` 为例。换服务器时，将域名、用户、项目目录及 managed Git 路径替换成实际值。

## 1. 准备 `context.env`

在**服务器**的仓库根目录执行。已部署过的机器保留现有文件，按需编辑。

```bash
uv sync --locked
sudo install -d -o root -g ubuntu -m 0750 /etc/dengcong-context
sudo test -e /etc/dengcong-context/context.env || \
  sudo install -m 0600 deploy/context-mcp/context.env.example /etc/dengcong-context/context.env
sudoedit /etc/dengcong-context/context.env
```

`context.env` 从[仓库模板](../deploy/context-mcp/context.env.example)初始化。managed Git 路径取自服务器上已验证的认知配置。数据库连接使用同一个发布数据库的 Gateway 只读账号。所需表权限见[数据库配置](cognition-gateway.md#systemd-与-caddy)。

```dotenv
DENGCONG_COGNITION_MODE=managed
DENGCONG_COGNITION_REPO=/absolute/path/to/managed.git
DENGCONG_DATABASE_URL=postgresql+psycopg://dengcong_context:REPLACE_ME@127.0.0.1:5432/dengcong
DENGCONG_CONTEXT_PUBLIC_URL=https://ai.vdcc.cn/mcp
DENGCONG_CONTEXT_CREDENTIALS_FILE=/etc/dengcong-context/codex-clients.json
```

`codex-clients.json` 是这次部署选用的文件名。新部署也可以使用 `clients.json`，文件路径以 `DENGCONG_CONTEXT_CREDENTIALS_FILE` 为准。测试阶段若只通过 SSH 隧道访问，可暂用 `http://127.0.0.1:8766/mcp`，接入 Caddy 时再切换为正式 HTTPS URL。

## 2. 获取 Token 和 `clients.json`

每个客户端各生成一枚令牌。**原始令牌留在客户端，服务端只收 SHA-256 摘要。** 已经验证过的令牌可以直接复用，部署 Caddy 无需换令牌。

下面在 **Mac 的 DengCong OS 仓库根目录**运行。它生成一枚 32 字节随机令牌，把原始值写入权限为 `0600` 的私有文件，只在终端输出摘要。已有同名文件时会停止。`private/` 已被 Git 忽略。

```bash
umask 077
mkdir -p private
python3 - <<'PY'
from hashlib import sha256
from pathlib import Path
import secrets

token = secrets.token_urlsafe(32)
with Path("private/dengcong-context.env").open("x") as credentials:
    credentials.write(f"DENGCONG_CODEX_CONTEXT_TOKEN={token}\n")
print(sha256(token.encode()).hexdigest())
PY
```

在**服务器**上用 `sudoedit /etc/dengcong-context/codex-clients.json` 创建或更新文件。把终端输出的 64 位小写十六进制摘要填入 `token_sha256`。已有 JSON 数组时，保留其他客户端的条目。建议为 Codex、Claude Code 等分配不同的 `client_id`。可用权限见[凭据与权限表](cognition-gateway.md#凭据与权限)。

```json
[
  {
    "client_id": "codex",
    "token_sha256": "REPLACE_WITH_64_LOWERCASE_HEX_DIGITS",
    "scopes": ["cognition:read"]
  }
]
```

```bash
sudo chown root:ubuntu /etc/dengcong-context/codex-clients.json
sudo chmod 0640 /etc/dengcong-context/codex-clients.json
sudo -u ubuntu python3 -m json.tool /etc/dengcong-context/codex-clients.json >/dev/null
```

如果前台测试已经用某个 `~/.gateway-clients.*` 文件返回 `status: ok`，可以将**那个已验证的文件**安装为上面配置的路径，并保留相同的客户端令牌。已有正式凭据文件时，先合并必要的客户端条目。

轮换时，把新令牌先生成到另一个私有文件，再原子替换服务端凭据 JSON 中对应客户端的摘要，最后切换客户端私有文件。Gateway 会在下一次认证时重新读取变化后的文件。删除对应条目即可撤销，其他客户端可以继续使用。

## 3. 用 systemd 启动 Gateway

首次安装时复制[单元模板](../deploy/context-mcp/dengcong-context.service)。服务已安装时，直接检查下面列出的路径和权限。

```bash
sudo test -e /etc/systemd/system/dengcong-context.service || \
  sudo install -m 0644 deploy/context-mcp/dengcong-context.service /etc/systemd/system/dengcong-context.service
sudoedit /etc/systemd/system/dengcong-context.service
```

本次部署修改了这些模板字段，其余隔离和重启选项沿用模板。`ReadOnlyPaths` 里的 managed Git 路径必须与 `context.env` 一致。

```ini
User=ubuntu
Group=ubuntu
WorkingDirectory=/home/ubuntu/github/dengcong-os
ExecStart=/home/ubuntu/github/dengcong-os/.venv/bin/python -m app.context_mcp_server --transport streamable-http --port 8766
ProtectHome=read-only
ReadOnlyPaths=/absolute/path/to/managed.git /etc/dengcong-context
```

如果前台测试的 Gateway 还在 `8766` 上运行，先在对应终端按 `Ctrl+C`，释放端口后启动 systemd 单元。

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now dengcong-context.service
sudo journalctl -u dengcong-context.service -n 25 --no-pager
```

服务应持续监听 `127.0.0.1:8766`。修改 `context.env` 或单元后，用 `sudo systemctl restart dengcong-context.service` 应用。编辑单元时先执行 `daemon-reload`。

## 4. 用 Caddy 开通 HTTPS

公网 DNS 将 `ai.vdcc.cn` 指向运行 Gateway 的服务器，云防火墙允许 TCP `80` 和 `443`。确认本机 `80`、`443` 和 `2019` 可用。若已由其他反代占用，先在现有反代上接入站点。`8766` 和 Caddy 管理端口 `2019` 继续监听回环。

在服务器执行 `cd /home/ubuntu/github/dengcong-os/deploy/caddy`，将下面一行写入该目录的 `.env`。这里填纯域名。

```dotenv
COGNITION_GATEWAY_HOST=ai.vdcc.cn
```

```bash
docker compose config --quiet && docker compose up -d --build
docker compose logs --tail=50 caddy
```

仓库里的容器用 host 网络访问 `127.0.0.1:8766`，站点只反代 `/mcp`。证书用 Docker 卷持久化。站点或路由的后续修改见[Caddy 配置与热重载](../deploy/caddy/README.md)。若 Gateway 仍用回环 URL，把 `DENGCONG_CONTEXT_PUBLIC_URL` 改为 `https://ai.vdcc.cn/mcp`，再重启 Gateway。

## 5. 验证与排错

在 Mac 验证 HTTPS。此次部署已确认匿名请求返回 `401`。

```bash
curl -sS -o /dev/null -w '%{http_code}\n' https://ai.vdcc.cn/mcp
```

在 Codex 的 `config.toml` 中，将 `[mcp_servers.dengcong_context]` 的 `url` 设为 `https://ai.vdcc.cn/mcp`。保留已配置的私有文件请求头助手，或使用 `bearer_token_env_var = "DENGCONG_CODEX_CONTEXT_TOKEN"` 从 Codex 启动环境读取令牌。使用一种认证来源。重开 Codex 并调用 `get_cognition_version`，成功时返回 `status: ok`、版本号和 Git commit。

| 现象 | 检查项 |
| --- | --- |
| 匿名请求 `401` | HTTPS 路由已响应，接着用有效令牌验证正式版本。 |
| 带令牌仍为 `401` | 检查运行中 Gateway 加载的凭据文件是否包含该令牌的正确摘要，以及 Codex 实际使用的令牌来源。 |
| `421` | 检查请求的 Host 和 `DENGCONG_CONTEXT_PUBLIC_URL` 中的域名是否一致。公网模式下，从服务器直连探测要加 `-H 'Host: ai.vdcc.cn'`。 |
| `502` 或服务器本机端口连接被拒 | 用 `sudo ss -ltnp 'sport = :8766'` 确认监听，再查 systemd 日志。`active (running)` 可能只是在自动重启时刚拉起。 |
| 日志反复出现 `Context public URL or credential file is invalid` | 核对 URL 是否以 `/mcp` 结尾、凭据文件路径是否正确、服务用户能否读取、文件是否为合法的客户端 JSON。 |
