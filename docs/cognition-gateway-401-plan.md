# Cognition Gateway 401 排查简报

让 Codex 通过现有 SSH 隧道调用 `dengcong_context.get_cognition_version`，取得正式认知版本号和 Git commit。

## 范围

- Mac 普通终端对 `127.0.0.1:8766/mcp` 的匿名请求已返回 `401`。Codex 调用同一入口也返回 `401`，工具未执行。
- Mac 普通终端使用本机保存的令牌调用 `tools/list`，也返回 `401`。先检查服务器当前 Gateway 进程读取的凭据文件，而不是先修改 Codex 配置。
- 验收由 Codex 发起，工具返回 `status: ok`、`version_number` 和 `git_commit`。排查仅记录状态和必要元数据。

## 建议步骤

- 确认监听 `8766` 的进程实际加载的 `DENGCONG_CONTEXT_CREDENTIALS_FILE`。建议为 Codex 换一枚新令牌，服务器写入其 SHA-256 摘要，本机私有文件写入同一枚令牌，并保留其他客户端的凭据。
- 在 Mac 终端重新验证认证，再从 Codex 调用 `get_cognition_version`。只有终端成功且 Codex 仍返回 `401` 时，才检查 Codex 的认证头配置。
