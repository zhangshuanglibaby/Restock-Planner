# 本地后端运行说明

> 当前导入采用四张业务工作表（或四份 CSV），供应商仅输入编号、名称和交期；参考补货量按交期加到货后备货天数计算，默认备货 7 天，不使用在途或采购排期。旧版批次停用，旧数据由用户手动清理。规则口径见[PRD](../docs/产品需求文档PRD.md)与[后端技术方案](../docs/后端技术方案文档.md)。

此目录实现任务 01 的认证基础、任务 02 的四文件 CSV 校验/原子导入/批次切换、任务 03 的 SKU 风险列表与决策详情、任务 04 的人工复核历史与结果导出、任务 05 的业务资料编辑与版本状态、任务 06 的向量检索、任务 07 的只读流式解释、任务 08 的持久对话与 AI 调用诊断，以及任务 10 的授权只读 MCP。本地命令从项目根目录执行（另有说明除外）。下面的配置均只供本地演示，请自行生成随机密码与会话密钥，不要把真实值提交到仓库。

从独立空库走通构造样例、认证、导入、规则决策、复核、资料检索、AI 问答/评测和 MCP 的操作步骤，见 [后端全链路验收](../docs/后端全链路验收.md)；文中区分自动化替身测试与须另行配置的真实模型人工验收。

## 1. 安装和配置

使用 Python 3.12 或以上，安装依赖：

```sh
python3.13 -m venv server/.venv
server/.venv/bin/python -m pip install -e './server[test]'
```

参照根目录 `.env.example` 设置环境变量；应用会自动读取 `server/.env`，同名进程环境变量优先于文件。该文件已被 `.gitignore` 忽略，切勿提交或在终端打印真实密钥。数据库和签名密钥仍须配置 `APP_DATABASE_URL` 与 `APP_SESSION_SECRET`；运行 Docker Compose 另需在 shell 中设置 `POSTGRES_USER`、`POSTGRES_PASSWORD`、`POSTGRES_DB`，应用读取 `.env` 不代表 Docker Compose 也会读取它。签名密钥必须至少 32 字符，建议用 `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'` 生成；不要使用示例占位值。连接地址示例：`postgresql+psycopg://<user>:<password>@127.0.0.1:5432/<database>`。若密码包含 URL 特殊字符，先对密码做 URL 编码。默认 `APP_TRUSTED_ORIGINS` 为 `http://localhost:8000,http://127.0.0.1:8000`；使用前端同源代理时应将前端页面的实际 Origin 加入该变量。只在本地可信 HTTP 环境使用：会话 cookie 未启用 Secure，不能直接部署到公网。

## 2. 数据库、迁移与账号

```sh
docker compose -p replenishment-local up -d --wait db
server/.venv/bin/alembic -c server/alembic.ini upgrade head
cd server && .venv/bin/python -m app.seed
```

第三条命令在 `server` 目录执行；完成后回到项目根目录。首次迁移会执行 `CREATE EXTENSION IF NOT EXISTS vector`；使用 `docker compose -p replenishment-local exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c 'SELECT extname FROM pg_extension WHERE extname = '\''vector'\'';'` 检查扩展。若旧库仍有业务批次，迁移 `0011` 保留其旧列及原值而不删除记录；现行应用只允许规则版本 5 的批次进入运营流程。用户手动清理旧数据后，再单独评估旧列清理，勿将历史记录改标为版本 5。重复执行初始化不会创建第二个 `admin`，也不会重置其密码。演示账号是 `admin/123456`，只用于本地开发。

## 3. 启动及调用

在 `server` 目录执行：

```sh
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

登录请求是 `POST /api/auth/login`，JSON 为 `{"username":"admin","password":"123456"}`；登录响应的 `data.csrf_token` 需要由客户端仅保存在内存，并在所有后续写操作中放到 `X-CSRF-Token` 请求头。所有写请求（包括登录）还必须携带与实际访问地址一致且包含在 `APP_TRUSTED_ORIGINS` 中的 `Origin`。浏览器经同源代理访问 `/api` 时自动附带；命令行调用需手动添加。读取身份使用 `GET /api/auth/me`，退出使用 `POST /api/auth/logout`，示例受保护接口为 `GET /api/protected`。成功格式为 `{"data":...,"meta":{"request_id":...}}`，失败格式为 `{"error":{"code":...,"message":...},"request_id":...}`；响应头 `X-Request-ID` 与响应体一致。退出后旧 cookie 在服务端被撤销。

## 4. 运营端 Excel 工作簿导入（推荐）

运营人员从「数据导入」页下载模板并上传一份 `.xlsx` 工作簿：四张中文业务工作表「商品尺码」「每日销售」「当前库存」「供应商交期」，另有可选「批次信息」表（A2 填库存快照日期）。供应商表固定为「供应商编号」「供应商名称」「补货交期天数」三列；表单只填写批次名称和数据基准日。商品尺码表含每 SKU 的开始在售日期：已开售窗口内无销售行按 0 件推定并在详情标记，七列表头商品表仍可作为现行规则输入，但开售日未知、缺行不推定为零销量。工作簿快照日期若与表单基准日不同则阻断。项目提供当前可导入的[四表样例工作簿](examples/sample/四表补货数据样例.xlsx)，其快照日为 `2026-11-19`；先「检查数据」再「确认导入」，正式导入重新校验。

`GET /api/import-batches/workbook/template` 下载中文四表模板和待填写快照日期的「批次信息」表；`POST /api/import-batches/workbook/inspect` 只上传 `workbook` 可只读识别 `as_of_date`（无批次信息时为 `null`）。`POST /api/import-batches/workbook/validate` 与 `POST /api/import-batches/workbook` 的 multipart 字段为 `name`、`as_of_date`、`workbook`，规则版本固定为 `5`，不得提交 `safety_days`。后端最大接受 8 MiB 工作簿，错误以中文工作表、Excel 行号和字段名定位。任意基准日有参考量时均可确认或调整；无参考量时保存核查备注。模型服务未配置不妨碍导入。

## 5. CSV 批次导入（开发/API 次路径）

所有接口要求登录；`POST`/`PUT` 须带可信同源 `Origin` 与登录响应的 `X-CSRF-Token`。`POST /api/import-batches/validate` 与 `POST /api/import-batches` 的 multipart 文本字段包括批次 `name`（1–120 字）、`as_of_date`（`YYYY-MM-DD`）；文件字段为 `skus.csv`、`daily_sales.csv`、`inventory.csv`、`suppliers.csv`。供应商 CSV 固定为 `supplier_code,supplier_name,lead_time_days` 三列；安全天数、采购排期和额外在途文件均会被拒绝。表头顺序、日期与字段范围见 PRD；每文件最多 2 MiB、10000 条数据行。

预检返回 `data.valid`、`data.files`（每份文件 `total_rows`、`valid_rows`、`error_rows`）和 `data.issues`（`file`、`row`、`field`、`code`、`message`），不写数据库。正式导入重新解析本次上传文件；错误返回 HTTP 422 的 `error.details`（同样的逐行定位），事务不会生成批次或修改当前批次。成功返回 `batch_id`、`current_batch_id` 和四份文件摘要。首次及以后每次成功导入都会自动将新批次设为当前批次；若需恢复旧批次，向 `PUT /api/import-batches/current` 发送 JSON `{"batch_id": 1}`。`GET /api/import-batches?page=1&page_size=20` 返回 `data.items`、`data.current_batch_id` 及分页 `meta`；每条含 `sku_count` 与 `record_counts`（按四份 CSV 分别计数）。批次 ID 只在本地数据库中生成。

## 6. SKU 风险列表与详情

登录后调用 `GET /api/batches/{batch_id}/skus` 查询指定导入批次，支持 `q`（SKU 编号、款号、款名、颜色或尺码文本）、`supplier`（供应商编号）、`risk`（需人工核查/存在断货风险/库存偏紧/需要补货/均值参考性弱/库存充足）、`review`（待处理/已确认/已调整/待补数据）、`page`（从 1 开始）、`page_size`（1–100）以及 `sort`（`risk` 默认、`sku_code`、`coverage_days`、`recommendation_units`）。列表固定备货 7 天，返回 `data.batch_id`、`data.as_of_date`、`data.items` 和 `meta.page/page_size/total/request_id`；按风险默认顺序排序，同组按未取整的覆盖天数升序。使用 `GET /api/batches/{batch_id}/skus/{sku_code}?stock_days=7` 查详情，备货天数可取 1–365，默认 7；详情返回销售窗口/逐日记录、分数形式的原始日均和覆盖天数、目标水位、计算式及到货前缺货告警。参考量按 `max(0,ceil(日均销量×(交期+备货天数)−可售库存))` 计算，默认备货 7 天，旧版批次在清理前不可查询或复核；详情参数只改变本次展示，不写库。无法计算时 `recommendation_units` 是 `null`，不等于零；复核状态由该批次 SKU 的最新复核记录推导，详情包含 `latest_review` 和按时间倒序的 `review_history`。两个接口只访问路径指定的批次，均不连接模型服务。批次或所属 SKU 不存在返回 404，未登录返回 401。

## 7. 人工复核与结果导出

先运行迁移 `server/.venv/bin/alembic -c server/alembic.ini upgrade head`。提交 `POST /api/batches/{batch_id}/skus/{sku_code}/reviews` 必须登录并携带可信 `Origin`、`X-CSRF-Token` 和非空 `Idempotency-Key`。规则 `5` 在任意基准日有参考量时都允许提交 `confirm` 或 `adjust`，请求可带 `stock_days`（1–365，省略为 7），备注选填；无确定参考量时只能提交 `needs_data` 且核查备注必填。服务端按提交的备货天数重算原参考量并核对动作，不接受客户端伪造 `original_units`；同一键同一请求重试返回原记录，异请求复用返回 409。复核只追加记录并保存备货天数快照，不改变库存。

`GET /api/reviews` 支持 `batch_id`、`sku_code`、带时区 ISO 时间 `start_at`/`end_at`、`action`（`confirm/adjust/needs_data`）、`page` 和 `page_size`（1–100），按时间倒序返回 `data.items` 与 `meta.total`。`GET /api/reviews/export` 使用同样筛选（不分页），下载 UTF-8 BOM 的 CSV，按时间正序包含批次、SKU、动作、原建议量、最终量、原因/备注、操作者和时间；用户可控文本若可被表格识别为公式，导出时会加单引号。文件仅是人工复核结果，并非采购单。

## 8. 业务资料与文本版本

运行 `server/.venv/bin/alembic -c server/alembic.ini upgrade head` 后启用资料表。默认 Markdown 资料目录为 `server/knowledge/`，可在启动服务前以 `APP_DOCUMENT_DIR` 指定专用持久目录；目录和数据库都须保留，重启后才能读取相同原文。资料 ID 为数据库整数主键，不是磁盘路径；内部文件名由服务器生成。目录及单篇正文文件不可是软链接，单篇 UTF-8 正文最多 256 KiB。

已登录用户可用 `POST /api/documents/upload` 上传 multipart 字段 `file`（安全文件名、UTF-8、`.md`、不超过 256 KiB），省略 `title` 时取文件名（不含扩展名），省略 `category` 时默认为 `general`。旧客户端仍可使用 `POST /api/documents` 提交 `{"title":"补货政策","content":"# 政策\n正文"}`，并可显式传原有四种类别 `replenishment_policy`、`supplier_constraints`、`size_rules`、`exception_handling`；旧资料类别原值保留。`GET /api/documents?page=1&page_size=20` 返回分页列表；`GET /api/documents/{id}` 返回正文；`PUT /api/documents/{id}` 只接受 `{"content":"# 更新后的正文"}`。写入仍须携带登录 cookie、同源 `Origin` 和 `X-CSRF-Token`。不存在的编号返回 404，非法类别、无效文件、超大正文及额外路径字段返回 422。

创建和正文修改会自动持久化排队任务（`index_build_id`），后台构建并在成功时激活；无须手动重建。**注意：修改 `server/examples/knowledge_sources/` 不会更新已保存的业务资料；默认 `server/knowledge/` 的正文和数据库索引也不能只改磁盘文件。若原有资料包含仅交期的旧公式，应从工作台「业务资料」逐篇核对、编辑为 `L+T` 规则，并等待索引成功激活；未更新前命中旧公式的 AI 问答会明确报错，不将其当作现行答案。** `GET /api/documents/reindex/current` 返回最新任务或 `null`，`GET /api/documents/reindex/{id}` 返回指定任务；任务状态为 `queued`（排队）、`building`（构建）、`updated`（已激活）或 `failed`（失败），并包含已完成数和总数。失败时可使用 `POST /api/documents/reindex` 重试。资料返回 `text_version`、`active_index_version`、`index_status`、`index_error` 和创建/更新时间；新建和修改后先是 `queued`，只有激活版本与当前文本版本一致且状态为 `updated` 才可被检索。修改中的旧版不再作为新问题的引用；历史回答的引用快照不变。

## 9. 向量重建与混合检索

安装更新后的依赖并执行 `server/.venv/bin/alembic -c server/alembic.ini upgrade head`。分片保留正文原文、标题、段落位置及文本版本；当前 pgvector 列为 1024 维。通过本机环境变量分别设置 `APP_EMBEDDING_URL`、`APP_EMBEDDING_MODEL`、`APP_EMBEDDING_API_KEY`（火山引擎多模态向量接口 `https://ark.cn-beijing.volces.com/api/v3/embeddings/multimodal`，文本以 `input: [{"type":"text","text":"..."}]` 提交，并显式发送 `dimensions: 1024`），可选 `APP_EMBEDDING_DIMENSIONS=1024` 和 `APP_EMBEDDING_TIMEOUT_SECONDS=10`。请先依据用户提供的端点协议核对兼容性；没有真实参数时接口不会伪装联网成功。API Key 不应写进代码、示例文件或日志。

已登录用户携带可信 `Origin` 和 `X-CSRF-Token` 上传或修改资料后自动排队构建；`GET /api/documents/reindex/current` 获取最新任务，轮询 `GET /api/documents/reindex/{id}` 可读 `document_count`、`completed_count`、`status`（`queued/building/updated/failed`）和脱敏的 `error`。失败时可用 `POST /api/documents/reindex` 重试。重建期间新修改自动合并进后续队列任务；维度不一致、模型超时或数据库失败不会激活候选版。已登录用户以 `GET /api/documents/search?q=交期规则` 获取 `data.status` 与 `data.items`；每项含真实 `document_id/title/heading/position/content/text_version/index_version`，中文子串和精确编号与 pgvector 余弦距离合并排序。`unbuilt` 表示暂无可检索的当前版本，`no_evidence` 表示无可靠引用，`embedding_unavailable` 表示向量服务不可用。搜索仅返回当前正文已激活的版本，失败不编造片段。部署前须执行 Alembic 迁移 `0008_document_queue`。自动测试使用可控向量替身并在独立 PostgreSQL 测试库运行；真实火山引擎联网调用需要使用已开通的模型或推理接入点，并分别验证通用与向量接口；测试替身不代表真实联网通过。

## 10. 单轮 AI 只读问答

在运行环境分别设置 `APP_CHAT_URL`（支持标准聊天补全 SSE 的火山引擎完整地址）、`APP_CHAT_MODEL`、`APP_CHAT_API_KEY`；可选 `APP_CHAT_TIMEOUT_SECONDS=30`。通用模型与向量模型的地址、ID 和密钥分开配置，缺少通用模型参数时 SSE 以 `error` 报告不可用，不返回预制业务答案。聊天地址应为 `https://ark.cn-beijing.volces.com/api/v3/chat/completions`；聊天适配器按实际 SSE 增量生成解释，真实连通仍需以当前配置验证。

已登录用户带同源 `Origin` 和 `X-CSRF-Token` 向 `POST /api/batches/{batch_id}/skus/{sku_code}/chat/stream` 发送 `{"question":"交期变动时如何补货？"}`。流的 `Content-Type` 为 `text/event-stream`；实际完成会话校验与政策检索节点后依次发送 `stage`（`name` 为 `context`、`policy`），开始生成时发送 `generate`，随后发送 `delta`（`text`）；成功末尾依次发送 `references`（`items` 含命中文档的真实版本和原文）及 `done`，失败或中途断流发送 `error` 而不发送 `done`。每条事件的 `request_id` 与响应头 `X-Request-ID` 相同。请求体不接受批次和 SKU 目标参数；明确要求切换对象或写入的提示词被拒绝，模型仅解释本轮检索到的现行规则和资料，不读取或编造具体 SKU 的建议数字。

## 11. 持久对话与调用诊断

每轮请求接受后立即记录问题和生成中状态，完成、失败或客户端断连后更新为对应终态；只有完成时保存完整回答及真实引用。近期五条同批次同 SKU 已完成对话只供指代理解，每轮仍重新查询业务事实和活跃索引。`GET /api/batches/{batch_id}/skus/{sku_code}/conversations?page=1&page_size=20` 分页返回历史问题、回答、引用、时间及规则/提示词/索引版本；切换批次或 SKU 不会合并对话。`GET /api/engineering/ai-runs` 和 `GET /api/engineering/ai-runs/{request_id}` 仅允许已登录管理员，返回真实模型标识、工具耗时、检索命中、token 用量（第三方未提供时为 null）、错误摘要和版本，均不包含密钥。升级后先运行 Alembic 迁移 `0006_chat_history`。

## 12. 工程评测运行与记录查询

先执行迁移 `0007_evaluations`。管理员携带登录 cookie、可信 `Origin` 和 `X-CSRF-Token`，向 `POST /api/engineering/evaluations` 提交 `{"batch_id": 1, "sku_code": "S"}`；省略 `batch_id` 使用当前批次。返回运行 `id` 和初始 `running` 状态；`GET /api/engineering/evaluations?page=1&page_size=20` 查询历史运行，`GET /api/engineering/evaluations/{id}?page=1&page_size=20` 查询逐例详情。详情包含固定问题、规则计算的预期检查项、实际回答和引用、客观判定、耗时、错误、提示词/规则/资料索引版本与每例 AI 请求 ID。`PUT /api/engineering/evaluations/{id}/cases/{case_id}/review` 提交 `{"note":"人工复核说明"}` 可标注失败或超时案例，但不改变自动判定。并发运行返回 409；整组运行期限由 `APP_EVALUATION_TIMEOUT_SECONDS` 控制（默认 120 秒），超时明确失败。评测复用真实只读问答工作流，但不读取或写入运营对话；模型回答不按用例 ID 预设。自动检查只核对工作流完成以及引用属于真实检索命中，不验证具体 SKU 的建议数字或回答语义质量。自动测试使用可控模型及向量替身；真实 `kimi-k3-1-pro` 和 `doubao-embedding-text` 调用需用户提供可用配置后另行人工验收，未在自动测试中验证。

## 13. 本地授权只读 MCP

任务 10 使用官方 Python MCP SDK 的 **stdio** 传输；这是独立本地进程，不开放 HTTP MCP 端口，也不让工作台前端改走 MCP。实现思路分三层：`app.security` 复用 HTTP 的签名、过期、账号状态及撤销检查；`app.mcp_server` 在每次发现/调用时先检查主体和参数，再复用 `load_decisions`、`review_filter`/`review_data`、`retrieve`；MCP 只做协议和响应形状转换，不另建数据库或复制计算规则。需先安装更新后的 `server/pyproject.toml` 依赖并完成数据库迁移，`APP_DATABASE_URL` 与 `APP_SESSION_SECRET` 与 HTTP 服务保持相同。

先在本机 HTTP 服务登录，安全地把响应中的 **HttpOnly `session` cookie 值**写入仅当前用户可读的文件（创建时即限制权限为 `0600`，例如在私有目录中使用进程 umask `077`，随后核对 `chmod 600 /path/to/session-token`）；不要把 cookie 值贴进聊天、命令参数、客户端配置、日志或版本库。可从可信浏览器开发工具或已登录的本地客户端 cookie 容器取得值，票据文件宜放在工作目录以外。将该文件绝对路径配置为 MCP 客户端启动进程的 `APP_MCP_SESSION_FILE`；其他 `APP_*` 配置与 HTTP 服务一致。不要通过客户端的 `env` 配置传递票据正文。示例客户端配置（按本机绝对路径替换路径）：

```json
{
  "mcpServers": {
    "replenishment-readonly": {
      "command": "/path/to/project/server/.venv/bin/python",
      "args": ["-m", "app.mcp_server"],
      "cwd": "/path/to/project/server",
      "env": {"APP_MCP_SESSION_FILE": "/path/to/session-token"}
    }
  }
}
```

客户端需支持配置子进程工作目录，或通过自身的启动方式将工作目录设为 `server/`。连接后使用 MCP `tools/list` 仅能发现 `sku_detail`（`{"batch_id":1,"sku_code":"S"}`）、`review_history`（同样的必需参数，可选 `page`/`page_size`，默认 1/20，上限 100）及 `policy_search`（`{"q":"交期规则"}`，2–200 字）三个只读工具；例如调用 `tools/call` 的 `sku_detail` 可将 `data` 与 `GET /api/batches/1/skus/S` 的 `data` 比较。`review_history` 对应 `GET /api/reviews?batch_id=1&sku_code=S`；`policy_search` 对应 `GET /api/documents/search?q=交期规则`，保留来源、版本和 `unbuilt`/`no_evidence`/`embedding_unavailable` 的真实状态。成功结果在文本和 `structuredContent` 中均为 HTTP 同形的 `data`/`meta.request_id`，拒绝调用返回 `isError=true` 的 `error.code`/`request_id`。从 `server` 目录用 `.venv/bin/python -m app.mcp_server` 可直接启动，标准输出仅用于 MCP 协议；标准错误日志只记录请求 ID、工具名和错误分类。

认证边界：启动时从属主为当前用户且权限不宽于 `0600` 的常规文件读取现有登录票据，每次列工具和调用都重新验证签名、期限、账号启用状态及数据库中的退出撤销记录；无有效票据不能发现或调用工具。登录及续期仍由现有 HTTP 接口负责，退出或过期后须重新登录并安全地更新票据文件、重启 MCP 子进程。连接本地客户端/进程及访问票据文件的用户应受到本机账户权限保护；stdio 不提供跨机器的身份委派、多用户隔离、客户端级独立授权或 HTTPS 安全边界，不应把进程及文件暴露给不可信用户。参数仅允许白名单字段，批次和 SKU 必须同时存在且匹配；没有复核写入、资料编辑、重建或采购发送工具。向量服务未配置/不可用时返回当前真实空命中或不可用状态，不借助通用聊天模型生成结果。真实向量端点的联网连通性需另用有效配置检查；自动化测试只使用可控替身。

## 14. 独立测试库

先用 PostgreSQL 在相同服务中创建独立数据库，例如 `CREATE DATABASE replenishment_test;`；将 `APP_TEST_DATABASE_URL` 指向该库，并保持 `APP_DATABASE_URL` 指向开发库（两者不可相同）。测试会在测试库内创建每次运行独立的随机 schema，执行真实 FastAPI 接口测试，结束后仅删除该 schema。运行：

```sh
cd server && .venv/bin/python -m pytest -q
```

运行测试前确保上述环境变量仍在当前 shell 中。测试不连接外部模型，不修改开发库数据。未配置会话签名密钥时，迁移和 API 均会明确报错，不会选择默认值。
