# DengCong OS 共享 Caddy

在 DengCong OS 的 Linux 服务器上独立运行，为本机服务提供 HTTPS。首个站点只将 `/mcp` 反代到 Cognition Gateway 的 `127.0.0.1:8766`，Gateway 继续校验 Bearer 令牌。交易 API 保留原有入口。

## 首次部署

首次部署 Gateway 时，先查看[完整部署手册](../../docs/认知网关-部署手册.md)中的 systemd、环境文件和客户端凭据步骤。

1. 确认服务器已安装 Docker Engine 和 Compose V2，且 TCP `80`、`443`、`2019` 可用。公网防火墙允许 TCP `80/443`，Caddy 管理端口 `2019` 与 Gateway 的 `8766` 仅监听回环。容器使用 [host 网络](https://docs.docker.com/engine/network/drivers/host/)访问宿主机的 Gateway。
2. 将认知域名的 DNS 指向该服务器，在本目录的 `.env` 中设置 `COGNITION_GATEWAY_HOST`，格式见 [`.env.example`](.env.example)。只填写小写域名，不含协议、端口或路径。将 Gateway 的 `DENGCONG_CONTEXT_PUBLIC_URL` 设置为 `https://<同一域名>/mcp`。Gateway 的 systemd、数据库及凭据说明见 [认知 Gateway](../../docs/认知网关-设计与接口.md#systemd-与-caddy)。
3. 在本目录构建和校验配置，再启动 Caddy。此处的容器取代同一服务器上的独立 Caddy 启动步骤。

```bash
docker compose config --quiet
docker compose build caddy
docker compose run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose up -d
docker compose logs --tail=50 caddy
```

检查 `https://<域名>/mcp` 的证书和响应。无令牌访问应返回 `401`。使用有效令牌从 MCP 客户端调用 `get_cognition_version`，确认返回 `status: ok` 和已验证版本。证书与 Caddy 运行数据通过 `/data` 和 `/config` 的命名卷保留。

另一个入口是 `https://<域名>:8443/mcp`。使用它时需放行 TCP `8443`。Caddy 转发的 `Host` 不带端口，因此 Gateway 的 `DENGCONG_CONTEXT_PUBLIC_URL` 仍使用原来的 `https://<域名>/mcp`。

如需同时公开 V1.1 Web 工作台，参照 [公网 HTTPS 接入手册](../../docs/工作台-v1.1-公网访问部署.md)合并 8443 站点并配置回环 Web 服务。

## 接入更多服务

在 `config/sites.d/` 为新域名新增一个 `.caddy` 文件，将请求反代到该服务的本机回环端口。服务若在 Docker 中运行，可将它的端口仅发布到宿主机 `127.0.0.1`。配置示例见 [Gateway 站点](config/sites.d/cognition-gateway.caddy)。

改动站点配置后，用当前容器校验并重载。若需回退，恢复上一个可用的站点文件，再执行相同命令。增删站点无需重建镜像。

```bash
docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
```

参考 [Caddy Docker 部署与重载](https://caddyserver.com/docs/running#docker-compose) 和 [官方镜像](https://hub.docker.com/_/caddy)。
