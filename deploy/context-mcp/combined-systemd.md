# 合并到 dengcong-os.service

此方案适用于现有单元以 `ubuntu` 在 `/home/ubuntu/github/dengcong-os` 运行的部署。Web 和 Gateway 一起启动和停止，各自加载原有环境配置。需要 systemd 247 或更新版本。Gateway 使用现有配置中的只读 PostgreSQL 账号，继续监听 `127.0.0.1:8766`。

1. 更新服务器上的代码，在部署目录执行 `uv sync --locked`。确认 `/etc/dengcong-context/context.env` 已配置，并且凭据文件可由 `ubuntu` 读取。环境文件本身可保持 root 所有、`0600`，由 systemd 通过 `LoadCredential` 提供给单元。
2. 安装 drop-in。若旧 `dengcong-context.service` 已经启动，先停止它，释放 `8766`。主单元重启会中断工作台连接。

```bash
sudo install -D -m 0644 deploy/context-mcp/dengcong-os-gateway.conf.example \
  /etc/systemd/system/dengcong-os.service.d/20-gateway.conf
sudo systemctl daemon-reload
sudo systemctl restart dengcong-os.service
sudo journalctl -u dengcong-os.service -n 50 --no-pager
```

3. 验证工作台和 `https://ai.vdcc.cn/mcp` 均可用，用 MCP 客户端调用 `get_cognition_version`。验证成功后，若旧 Gateway 单元已启用，执行 `sudo systemctl disable dengcong-context.service`。

合并后两个进程共享 systemd 单元与运行用户，独立 Gateway 单元的文件系统隔离不再适用。两者任一退出都会触发整个 `dengcong-os.service` 重启。

回退时移除 `20-gateway.conf`，执行 `sudo systemctl daemon-reload` 并重启 `dengcong-os.service`。如原先运行了独立 Gateway，再恢复该单元。
