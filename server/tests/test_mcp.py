import json  # 解析 MCP 文本工具结果并逐字段对照 HTTP 响应。
import os  # 为子进程设置隔离测试库与本地票据文件路径。
import stat  # 检查自动测试使用的凭据文件权限。
from pathlib import Path  # 保存只供本地进程读取的会话票据。
import anyio  # 使用真实 stdio 客户端访问 MCP 服务。
import pytest  # 验证标准 MCP 错误与安全文件的拒绝路径。
from fastapi.testclient import TestClient  # 与现有 HTTP 接口对照读取结果。
from mcp import ClientSession  # 执行正式协议初始化、发现和工具调用。
from mcp.client.stdio import StdioServerParameters, stdio_client  # 启动本地 MCP 子进程而非直接调用装饰函数。
from mcp.shared.exceptions import McpError  # 只捕获已知的 MCP 远端认证错误。
from app.config import get_settings  # 与 HTTP 服务共享索引配置。
from app.db import engine  # 确保 stdio 子进程使用隔离测试库。
from sqlalchemy import delete, select, text  # 保存并恢复其他测试资料的索引状态。
from sqlalchemy.orm import Session  # 在测试数据库中隔离清除本例产生的资料。
from app.models import Document, DocumentChunk, IndexBuild  # 清理本例索引并恢复其他用例的资料状态。
from app.mcp_server import load_token  # 验证凭据文件的权限保护。
from test_search import FakeEmbeddings, add_document, rebuild  # 复用可控向量替身验证版本切换。
from test_sku_decisions import login, upload  # 通过现有真实 HTTP 接口准备批次和登录票据。


async def connect(token_file: Path, calls: list[tuple[str, dict]]) -> tuple[list[str], list]:  # 客户端使用标准协议完成现场可复现的完整链路。
    with engine.connect() as db:  # 子进程必须读取本轮测试随机 schema 中的账号和业务数据。
        schema = db.scalar(text("SELECT current_schema()"))  # 只采用数据库实际报告的当前 schema。
    env = {**os.environ, "APP_MCP_SESSION_FILE": str(token_file), "APP_DATABASE_URL": os.environ["APP_TEST_DATABASE_URL"]}  # 子进程连接测试数据库而非开发数据库。
    env["PGOPTIONS"] = f"-c search_path={schema},public"  # 在独立连接中指向本轮隔离 schema 与 pgvector 扩展。
    params = StdioServerParameters(command=os.sys.executable, args=["-m", "app.mcp_server"], cwd=str(Path(__file__).resolve().parents[1]), env=env)  # 以实际 Python 进程启动服务。
    async with stdio_client(params) as (reader, writer):  # 使用 MCP 官方 stdio 客户端连接。
        async with ClientSession(reader, writer) as session:  # 客户端维护正式协议会话。
            await session.initialize()  # 在发现工具前先完成标准握手。
            tools = await session.list_tools()  # 从服务端动态取得真实工具列表。
            results = [await session.call_tool(name, arguments) for name, arguments in calls]  # 执行参数化的真实工具请求。
            return [tool.name for tool in tools.tools], results  # 将发现与执行结果交给测试断言。


def text_result(result) -> dict:  # 兼容 MCP 客户端的标准文本返回结构。
    return json.loads(result.content[0].text)  # 保留真实协议返回的请求 ID 和错误分类。


def ticket(client: TestClient, path: Path) -> Path:  # 从真实登录 cookie 提取客户端当前会话。
    token = client.cookies.get("session")  # 仅使用 HTTP 登录签发的原始票据。
    assert token  # 匿名客户端不得通过测试辅助函数获得伪造授权。
    path.write_text(token, encoding="utf-8")  # 将票据保存到本轮测试目录。
    path.chmod(0o600)  # 仅当前用户可读取该文件。
    assert stat.S_IMODE(path.stat().st_mode) == 0o600  # 确认本地凭据未暴露给其他用户。
    return path  # 将路径交给 stdio 子进程。


def test_real_client_matches_http_and_rejects_bad_inputs(client: TestClient, tmp_path: Path):  # 校验三个工具发现、数据一致及拒绝路径。
    headers = login(client)  # 经真实 HTTP 登录取得有效会话。
    first = upload(client, headers, inventory=8)  # 导入旧批次 SKU。
    second = upload(client, headers, inventory=20)  # 同名 SKU 在新批次具有不同决策。
    response = client.post(f"/api/batches/{first}/skus/S/reviews", headers={**headers, "Idempotency-Key": "mcp-review"}, json={"action": "confirm"})  # 用现有 HTTP 写接口生成唯一复核记录。
    assert response.status_code == 200, response.text  # MCP 本身没有创建复核的权限。
    expected_detail = client.get(f"/api/batches/{first}/skus/S").json()["data"]  # 读取旧批次原始 HTTP 详情。
    expected_reviews = client.get("/api/reviews", params={"batch_id": first, "sku_code": "S"}).json()  # 读取现有 HTTP 历史。
    expected_search = client.get("/api/documents/search", params={"q": "交期规则"}).json()["data"]  # 未建索引时也应与 HTTP 的真实状态一致。
    calls = [("sku_detail", {"batch_id": first, "sku_code": "S"}), ("review_history", {"batch_id": first, "sku_code": "S"}), ("policy_search", {"q": "交期规则"}), ("sku_detail", {"batch_id": second, "sku_code": "S"}), ("sku_detail", {"batch_id": first, "sku_code": "absent"}), ("review_history", {"batch_id": first, "sku_code": "absent"}), ("policy_search", {"q": "x"}), ("sku_detail", {"batch_id": first, "sku_code": "S", "write": True}), ("submit_review", {"batch_id": first, "sku_code": "S"})]  # 同时覆盖合法、错配、恶意字段和写入工具名。
    names, results = anyio.run(connect, ticket(client, tmp_path / "session"), calls)  # 使用实际本地客户端执行完整协议。
    assert names == ["sku_detail", "review_history", "policy_search"]  # 列表里没有任何写工具。
    assert all(not result.isError for result in results[:4])  # 三种读能力及历史批次都能正常调用。
    assert text_result(results[0])["data"] == expected_detail  # 精确比较全部 SKU 计算证据。
    assert text_result(results[1])["data"] == expected_reviews["data"]  # 复核历史与 HTTP 同序同内容。
    assert text_result(results[1])["meta"]["total"] == expected_reviews["meta"]["total"]  # 总数与 HTTP 一致。
    assert text_result(results[2])["data"] == expected_search  # 检索状态与 HTTP 一致且不伪造片段。
    assert text_result(results[3])["data"]["recommendation_units"] == 6  # 同名 SKU 新批次不返回旧批次计算结果。
    assert text_result(results[0])["data"]["review_history"][0]["id"] == response.json()["data"]["id"]  # 旧批次返回实际保存的复核记录。
    assert all(item.isError for item in results[4:])  # 错误 SKU、恶意参数及未知写工具均安全拒绝。
    assert [text_result(item)["error"]["code"] for item in results[4:]] == ["NOT_FOUND", "NOT_FOUND", "INVALID_REQUEST", "INVALID_REQUEST", "INVALID_REQUEST"]  # 错误分类稳定且无越权写入。
    assert all(len(text_result(item).get("request_id", text_result(item).get("meta", {}).get("request_id", ""))) == 32 for item in results)  # 成功及失败均提供可关联的追踪编号。
    assert client.get("/api/reviews", params={"batch_id": first}).json()["meta"]["total"] == 1  # MCP 拒绝路径没有副作用。


def test_bad_parameters_and_revocation_after_discovery(client: TestClient, tmp_path: Path):  # 同一连接中每次调用都检查权限与输入形状。
    headers = login(client)  # 获取真实登录票据。
    batch = upload(client, headers)  # 创建可读取的 SKU。
    async def probe() -> tuple[list, list]:  # 在同一协议会话中模拟参数攻击和登录退出。
        token_file = ticket(client, tmp_path / "session")  # 子进程使用现有有效会话。
        with engine.connect() as db:  # 获取测试数据库当前的随机隔离 schema。
            schema = db.scalar(text("SELECT current_schema()"))  # 不猜测测试夹具的随机名称。
        env = {**os.environ, "APP_MCP_SESSION_FILE": str(token_file), "APP_DATABASE_URL": os.environ["APP_TEST_DATABASE_URL"], "PGOPTIONS": f"-c search_path={schema},public"}  # 指向本轮隔离数据。
        params = StdioServerParameters(command=os.sys.executable, args=["-m", "app.mcp_server"], cwd=str(Path(__file__).resolve().parents[1]), env=env)  # 启动真实 MCP 服务进程。
        async with stdio_client(params) as (reader, writer):  # 连接标准 MCP 通道。
            async with ClientSession(reader, writer) as session:  # 保持同一授权连接。
                await session.initialize()  # 执行标准握手。
                await session.list_tools()  # 登录有效时可以发现只读工具。
                invalid = [await session.call_tool("sku_detail", value) for value in ({"batch_id": True, "sku_code": "S"}, {"batch_id": batch, "sku_code": "S", "operator_id": 1}, {"batch_id": batch, "sku_code": "S" * 81}, {"batch_id": batch, "sku_code": "S", "page_size": 999})]  # 布尔、越权字段、超长及非预期分页均拒绝。
                assert client.post("/api/auth/logout", headers=headers).status_code == 200  # 退出时服务进程仍在运行。
                revoked = await session.call_tool("sku_detail", {"batch_id": batch, "sku_code": "S"})  # 发现工具并不保留授权。
                return invalid, [revoked]  # 交给外层验证拒绝状态与请求 ID。
    invalid, revoked = anyio.run(probe)  # 通过真实本地协议与 HTTP 退出联动。
    assert all(result.isError and text_result(result)["error"]["code"] == "INVALID_REQUEST" for result in invalid)  # 不执行恶意参数。
    assert revoked[0].isError and text_result(revoked[0])["error"]["code"] == "UNAUTHORIZED"  # 会话撤销立即拒绝后续调用。


def test_anonymous_and_revoked_session_are_rejected(client: TestClient, tmp_path: Path):  # 客户端不能靠启动子进程绕过 HTTP 会话。
    headers = login(client)  # 建立正常登录作为撤销测试的前提。
    batch = upload(client, headers)  # 创建能够判断授权边界的真实业务数据。
    valid = ticket(client, tmp_path / "valid")  # 票据文件只含真实签名会话。
    invalid = tmp_path / "invalid"  # 另建伪造票据验证匿名路径。
    invalid.write_text("forged-ticket", encoding="utf-8")  # 没有签名的字符串不能构成主体。
    invalid.chmod(0o600)  # 保证错误只来自认证而非文件权限。
    with pytest.raises(ExceptionGroup, match="unhandled errors") as invalid_error:  # stdio 任务组将远端 MCP 错误包裹为异常组。
        anyio.run(connect, invalid, [("sku_detail", {"batch_id": batch, "sku_code": "S"})])  # 使用真实协议发起未授权请求。
    assert isinstance(invalid_error.value.exceptions[0].exceptions[0], McpError) and "请先登录" in str(invalid_error.value.exceptions[0].exceptions[0])  # 拒绝信息不包含数据库详情。
    assert client.post("/api/auth/logout", headers=headers).status_code == 200  # HTTP 退出立即撤销原票据。
    with pytest.raises(ExceptionGroup, match="unhandled errors") as revoked_error:  # 已撤销票据无法再次发现工具。
        anyio.run(connect, valid, [("sku_detail", {"batch_id": batch, "sku_code": "S"})])  # 用已撤销的凭据重新连接。
    assert isinstance(revoked_error.value.exceptions[0].exceptions[0], McpError) and "请先登录" in str(revoked_error.value.exceptions[0].exceptions[0])  # 不能绕过退出状态。


def test_session_file_permissions(tmp_path: Path):  # 限制本地文件不能由其他用户读取。
    file = tmp_path / "session"  # 创建本轮临时凭据路径。
    file.write_text("signed", encoding="utf-8")  # 测试仅使用无效占位票据而非真实密钥。
    file.chmod(0o644)  # 模拟意外允许其他用户读取。
    with pytest.raises(ValueError, match="0600"):  # 文件权限未收紧时应拒绝启动。
        load_token(str(file))  # 不应读取宽权限凭据文件。
    file.chmod(0o600)  # 修正凭据权限。
    assert load_token(str(file)) == "signed"  # 正常权限时读取原文供后续验签。
    link = tmp_path / "linked-session"  # 软链接不能成为读取其他文件的入口。
    link.symlink_to(file)  # 模拟同用户误将符号链接用作凭据文件。
    with pytest.raises(OSError):  # 打开时禁止跟随软链接。
        load_token(str(link))  # 不让凭据路径跳转到检查外的目标。


def test_policy_search_uses_active_index_and_truthful_failures(client: TestClient, tmp_path: Path):  # 验证资料版本切换和模型不可用的真实状态。
    settings = get_settings()  # 使用同一份业务配置。
    previous = settings.document_dir  # 测试完成后还原资料根目录。
    settings.document_dir = tmp_path / "knowledge"  # 不污染开发资料原文。
    fake = FakeEmbeddings()  # 使用测试替身只验证业务版本，不联网。
    client.app.state.embedding_provider = fake  # HTTP 重建与检索共享替身。
    with Session(engine) as db:  # 记录重建前已经存在的其他用例资料状态。
        original_documents = {document.id: (document.active_index_version, document.index_status, document.index_error) for document in db.scalars(select(Document)).all()}  # 保存版本、索引状态和错误。
        original_chunks = set(db.scalars(select(DocumentChunk.id)).all())  # 标识本例重建意外为其他文档生成的新增分片。
        original_builds = set(db.scalars(select(IndexBuild.id)).all())  # 区分原本任务和当前测试新建的任务。
    try:  # 即使断言失败仍恢复全局配置。
        headers = login(client)  # 获取有效的 HTTP 会话。
        token = client.cookies.get("session")  # 供进程内 MCP 测试复用相同的签名票据。
        row = add_document(client, headers, "# 交期\n交期旧版规则须复核。")  # 创建第一版资料。
        assert rebuild(client, headers)["status"] == "updated"  # 先实际建立数据库索引。
        from app.mcp_server import execute  # 子进程不能传递测试替身，进程内调用同一 MCP 执行器验证向量行为。
        old = execute("policy_search", {"q": "交期旧版规则"}, token, "old-request", fake)["data"]  # 读取已激活旧版本。
        assert old == client.get("/api/documents/search", params={"q": "交期旧版规则"}).json()["data"]  # 与 HTTP 返回相同来源。
        assert any(item["document_id"] == row["id"] and item["text_version"] == 1 for item in old["items"])  # 真实版本和来源可定位。
        changed = client.put(f"/api/documents/{row['id']}", headers=headers, json={"content": "# 交期\n交期新版规则须复核。"}).json()["data"]  # 编辑不会自动激活新版。
        assert changed["active_index_version"] == 1  # 新索引未完成时保留旧资料版本。
        fake.mode = "dimension"  # 模拟重建模型维度错误。
        assert rebuild(client, headers)["status"] == "failed"  # 真实失败不切换指针。
        fake.mode = "ok"  # 恢复查询模型。
        assert not any(item["document_id"] == row["id"] for item in execute("policy_search", {"q": "交期旧版规则"}, token, "failed-request", fake)["data"]["items"])  # 新正文未索引时旧版禁止引用。
        assert rebuild(client, headers)["status"] == "updated"  # 修复后成功激活新版。
        current = execute("policy_search", {"q": "交期新版规则"}, token, "new-request", fake)["data"]  # MCP 立即读取激活索引。
        assert current == client.get("/api/documents/search", params={"q": "交期新版规则"}).json()["data"]  # 保证资料片段与 HTTP 同口径。
        assert any(item["text_version"] == 2 for item in current["items"])  # 新版来源和内容都真实。
        assert all(item["text_version"] == 2 for item in execute("policy_search", {"q": "交期旧版规则"}, token, "stale-request", fake)["data"]["items"] if item["document_id"] == row["id"])  # 只检查本例资料的失活旧分片，不限制其他用例的资料版本。
        fake.mode = "timeout"  # 查询时模拟向量模型不可用。
        unavailable = execute("policy_search", {"q": "交期新版规则"}, token, "error-request", fake)["data"]  # 不返回缓存的成功结果。
        assert unavailable == {"status": "embedding_unavailable", "items": []}  # 明确服务不可用而非编造证据。
    finally:  # 保持其余测试不受当前文档目录影响。
        with Session(engine) as db:  # 在测试 schema 中恢复资料和任务的测试前状态。
            for document_id, (version, status, error) in original_documents.items():  # 不删除其他用例已经创建的资料。
                document = db.get(Document, document_id)  # 从真实测试库取得原有文档。
                document.active_index_version, document.index_status, document.index_error = version, status, error  # 撤销当前测试重建所改变的指针和状态。
            db.execute(delete(DocumentChunk).where(DocumentChunk.id.not_in(original_chunks)))  # 删除当前测试产生的新分片。
            db.execute(delete(IndexBuild).where(IndexBuild.id.not_in(original_builds)))  # 删除当前测试产生的重建任务。
            if "row" in locals():  # 只有实际创建成功才清理本例资料。
                db.execute(delete(Document).where(Document.id == row["id"]))  # 移除本例创建的资料元数据。
            db.commit()  # 保证后续测试只看到原有的激活状态。
        settings.document_dir = previous  # 还原原始资料目录。
