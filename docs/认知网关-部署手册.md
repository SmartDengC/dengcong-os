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

下面在**客户端机器**的 DengCong OS 仓库根目录运行。命令生成一枚含 32 字节随机数据的 URL 安全令牌，把原始值写入权限为 `0600` 的私有文件，只在终端输出摘要。已有同名文件时会停止。`private/` 已被 Git 忽略。

示例为 Codex 生成令牌。为 OpenCode 首次生成或轮换时，用下表替换 `python3 -` 后面的文件名和变量名。

| 客户端 | 私有文件 | 环境变量 |
| --- | --- | --- |
| Codex | `private/dengcong-context.env` | `DENGCONG_CODEX_CONTEXT_TOKEN` |
| OpenCode 初次接入 | `private/dengcong-opencode.env` | `DENGCONG_OPENCODE_CONTEXT_TOKEN` |
| OpenCode 轮换 | `private/dengcong-opencode-next.env` | `DENGCONG_OPENCODE_CONTEXT_TOKEN` |

```bash
umask 077
mkdir -p private
python3 - private/dengcong-context.env DENGCONG_CODEX_CONTEXT_TOKEN <<'PY'
from hashlib import sha256
from pathlib import Path
import secrets
import sys

credential_file, token_variable = sys.argv[1:]
token = secrets.token_urlsafe(32)
with Path(credential_file).open("x") as credentials:
    credentials.write(f"{token_variable}={token}\n")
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
| 带令牌仍为 `401` | 检查运行中 Gateway 加载的凭据文件是否包含该令牌的正确摘要，再确认实际发起请求的客户端进程加载了原始令牌。 |
| `421` | 检查请求的 Host 和 `DENGCONG_CONTEXT_PUBLIC_URL` 中的域名是否一致。公网模式下，从服务器直连探测要加 `-H 'Host: ai.vdcc.cn'`。 |
| `502` 或服务器本机端口连接被拒 | 用 `sudo ss -ltnp 'sport = :8766'` 确认监听，再查 systemd 日志。`active (running)` 可能只是在自动重启时刚拉起。 |
| 日志反复出现 `Context public URL or credential file is invalid` | 核对 URL 是否以 `/mcp` 结尾、凭据文件路径是否正确、服务用户能否读取、文件是否为合法的客户端 JSON。 |

## OpenCode

以下步骤用于将 Cognition Gateway 配置为 OpenCode v2 中的 `dengcong-os` MCP 服务。

### 1. 在客户端生成令牌

在运行 OpenCode 的机器上，进入 DengCong OS 仓库根目录。执行[第 2 节的令牌生成命令](#2-获取-token-和-clientsjson)，将 `python3 -` 后的两个参数改为 `private/dengcong-opencode.env DENGCONG_OPENCODE_CONTEXT_TOKEN`。私有文件保存原始令牌，终端输出的 SHA-256 摘要用于下一步登记。

### 2. 在 Gateway 登记客户端

在服务器上确认 Gateway 的环境文件设置了哪一条凭据文件路径。仓库的 systemd 部署从 `/etc/dengcong-context/context.env` 加载 Gateway 配置。

```bash
sudo grep -E '^[[:space:]]*DENGCONG_CONTEXT_CREDENTIALS_FILE[[:space:]]*=' \
  /etc/dengcong-context/context.env
```

如果没有输出，先按[第 1 节](#1-准备-contextenv)设置凭据文件路径，按[第 2 节](#2-获取-token-和-clientsjson)创建 JSON 文件并授予服务用户读取权限，再重启 Gateway 以加载新路径。对于已有的凭据文件，在该路径指向的 JSON 数组中加入下面的对象，并保留已有客户端条目。把占位符替换为刚生成的 64 位小写十六进制摘要。

```json
{
  "client_id": "opencode",
  "token_sha256": "REPLACE_WITH_64_LOWERCASE_HEX_DIGITS",
  "scopes": ["cognition:read"]
}
```

对于已有的凭据文件，先编辑同目录的副本，保留原文件的所有者和权限，并以 Gateway 服务用户校验 JSON，再用 `mv` 原子替换原文件。下面以 `/etc/dengcong-context/clients.json` 和服务用户 `ubuntu` 为例，执行前换成实际值。Gateway 会在下一次认证时加载新文件，无需重启。

```bash
credentials=/etc/dengcong-context/clients.json
staged=$(sudo mktemp "${credentials}.XXXXXX") &&
  sudo cp --preserve=mode,ownership -- "$credentials" "$staged" &&
  sudoedit "$staged" &&
  sudo -u ubuntu python3 -m json.tool "$staged" >/dev/null &&
  sudo mv -- "$staged" "$credentials"
```

### 3. 在 OpenCode 配置 `dengcong-os`

先用 `opencode --version` 确认终端运行的是 v2。在客户端的 `~/.config/opencode/opencode.json` 中合并以下条目，保留原有的 `mcp.servers`。`url` 填实际 HTTPS `/mcp` 地址，包括部署使用的端口。示例中的 `dengcong-os` 是 OpenCode 里显示的服务名，Gateway 侧的 `client_id` 则是上一节登记的 `opencode`。 [OpenCode 远程 MCP 配置](https://opencode.ai/docs/mcp-servers/)

```json
{
  "mcp": {
    "servers": {
      "dengcong-os": {
        "type": "remote",
        "url": "https://ai.vdcc.cn:8443/mcp",
        "oauth": false,
        "headers": {
          "Authorization": "Bearer {env:DENGCONG_OPENCODE_CONTEXT_TOKEN}"
        }
      }
    }
  }
}
```

### 4. 配置共享后台并验证

CLI 和桌面版使用共享后台时，由后台读取这个环境变量。在终端 `source` 私有文件只会影响当前 shell 和它启动的进程。用 `opencode service set env` 将变量保存到 OpenCode 的私有服务配置（macOS 默认是 `~/.config/opencode/service.json`）。设置变量会停止正在运行的后台，随后用 `service start` 启动。服务配置包含原始令牌，避免分享配置文件或 `opencode service get env` 的输出。 [OpenCode 后台服务环境变量](https://opencode.ai/docs/network/#service)

首次接入时，在客户端仓库根目录执行以下命令。

```bash
(
  unset DENGCONG_OPENCODE_CONTEXT_TOKEN
  source private/dengcong-opencode.env &&
    test -n "${DENGCONG_OPENCODE_CONTEXT_TOKEN:-}" &&
    opencode service set env DENGCONG_OPENCODE_CONTEXT_TOKEN "$DENGCONG_OPENCODE_CONTEXT_TOKEN" &&
    opencode service start
) && opencode mcp list
```

`opencode mcp list` 应显示 `dengcong-os connected`。如果服务刚启动时列表为空，等后台初始化后再查一次。随后在 OpenCode 中调用 `get_cognition_version`，确认返回 `status: ok`。 [OpenCode 已知的列表初始化问题](https://github.com/anomalyco/opencode/issues/54192)

### 轮换令牌

1. 按[令牌生成步骤](#1-在客户端生成令牌)把新令牌生成到 `private/dengcong-opencode-next.env`，使用同一个环境变量名。如果该文件已存在，选一个新文件名，并在下面的 `source` 命令中使用该文件名。
2. 按[服务端登记步骤](#2-在-gateway-登记客户端)，把现有 `client_id: opencode` 条目的 `token_sha256` 改成新摘要，保留 `client_id` 和 `scopes`，然后原子替换凭据文件。
3. 在客户端仓库根目录执行以下命令，更新 OpenCode 共享后台的令牌。

   ```bash
   (
     source private/dengcong-opencode-next.env &&
     test -n "$DENGCONG_OPENCODE_CONTEXT_TOKEN" &&
     opencode service set env DENGCONG_OPENCODE_CONTEXT_TOKEN "$DENGCONG_OPENCODE_CONTEXT_TOKEN" &&
     opencode service start
   )
   opencode mcp list
   ```

确认 `dengcong-os connected`，再调用 `get_cognition_version`，检查是否返回 `status: ok`。

Gateway 加载新摘要后，旧令牌会被拒绝。服务器更新到 OpenCode 加载新令牌之间，现有客户端可能短暂收到 `401`。
