# DengCong OS V0.3 — SuperMew 只读适配器

本增量基于 V0.2 remote-pg 完整包。请先提交或备份本地改动，再合并文件；勿覆盖自己的 `.env`、`uv.lock` 或数据库。无需再次建表、导入 DEC-0001 或更改现有 MCP 客户端启动参数。

## 1. 先确认服务器部署接口（不需要密钥）

在自己的 Mac 上运行：

```bash
curl -fsS --max-time 15 http://132.232.242.223:8010/openapi.json -o /tmp/supermew-openapi.json
python3 -c 'import json; d=json.load(open("/tmp/supermew-openapi.json")); print("\n".join(f"{m.upper()} {p}" for p, v in d["paths"].items() for m in v if m in {"get","post","put","patch","delete"}))'
```

若返回 404，使用浏览器打开该服务的 `/docs`，或在服务器的实际部署源码/反向代理中核对 OpenAPI 路径。不要输出账号、密钥、认证头或知识库文档。

公开仓库 main 的 `backend/rag/utils.py` 提供 `retrieve_documents`；所查路由聚合未单列检索路由。线上版本未确认，**下面是拟定契约，并非已有接口**。

## 2. 目标契约（优先复用部署中符合要求的已有接口）

POST `/api/v1/knowledge/retrieve`（建议路径），Bearer 认证，通过服务端授权的知识库范围；请求 JSON：

```json
{"query":"RAG 如何进行混合检索？","top_k":5,"knowledge_base_id":"实际知识库ID"}
```

响应 JSON（示例，非真实查询）：

```json
{"docs":[{"text":"示例原文片段","filename":"rag.pdf","chunk_id":"chunk-1","document_id":"doc-1","document_version_id":"v1","page_number":3,"score":0.8}],"meta":{}}
```

服务端应从已认证主体推导 tenant_id，校验该主体有指定 knowledge_base_id 的读取权限，不允许客户端任意指定租户；复用实际部署版本的检索函数及已发布的文档版本，不直接查询底层数据库、不执行问答生成、不新增索引。限制查询长度 4000、top_k 1–20，遵守现有限流及超时。保留来源与检索错误语义，不把故障当成空结果。不将管理员账号或用户密码写入适配器。对服务端的实际改动尚未实施。

如果现有接口不符合契约，先根据部署版本实现上述 API（或针对现有原始检索接口修改客户端映射），再进行联调。

## 3. 合并增量并更新 uv 依赖

```bash
uv sync
uv run python -m pytest -q
```

向现有 `.env` **追加**以下配置，保留原有数据库及 Skill 环境变量。实际地址应使用 HTTPS 或经 SSH 隧道连接本地回环地址；不要把 Bearer token 经公网明文 HTTP 传输。

```dotenv
SUPERMEW_RETRIEVE_URL='https://your-domain.example/api/v1/knowledge/retrieve'
SUPERMEW_TOKEN='在本机填写只读凭据'
SUPERMEW_KNOWLEDGE_BASE_ID='在本机填写有权访问的知识库ID'
```

若只有远程 HTTP 服务，可先通过自己的 SSH 账号建立隧道（前提是该端口在 SSH 主机可达）：

```bash
ssh -N -L 127.0.0.1:18010:127.0.0.1:8010 your-ssh-user@132.232.242.223
```

此时将 URL 改成 `http://127.0.0.1:18010/api/v1/knowledge/retrieve`（路径以实际契约为准）。隧道必须保持连接。不要将 `.env` 提交 Git。

## 4. MCP 验收

重启原有 Codex/OpenCode 会话，让客户端重新发现工具。调用 `search_knowledge`，query 选一条你确认已入库的知识，top_k=5。检查返回的 matches 确实包含原文、文件名、来源 ID 与适用的页码、版本；无命中应返回空数组，连接或鉴权失败应显式报错。再用 `search_decisions` 查询 Python，确认旧工具仍返回 DEC-0001。

当前验证：18 项测试在现有 Python 环境通过（原 9 项及新增 9 项）；HTTP 测试采用 MockTransport。未实测远程 SuperMew、MCP SDK 客户端注册和 uv 锁文件；不能声称已连通。原数据库、Skill、SuperMew 服务未修改。新增接口只读取知识，不存入正式个人认知。
