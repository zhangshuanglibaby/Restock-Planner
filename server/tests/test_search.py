"""以可控向量替身验证真实 HTTP、pgvector 与版本切换。"""  # 这些测试不是联网火山引擎验收。
from pathlib import Path  # 隔离每轮资料原文目录。
from time import monotonic, sleep
import pytest
import app.main as main_module
from types import SimpleNamespace  # 给模型适配器提供不含真实密钥的测试配置。
import json  # 核查多模态向量请求的实际 JSON 负载。
import httpx  # 使用请求替身验证第三方错误不泄漏。
from fastapi.testclient import TestClient  # 调用受保护 HTTP 接口。
from sqlalchemy import select  # 查询实际分片和任务持久化结果。
from sqlalchemy.orm import Session  # 在独立 PostgreSQL 测试库校验。
from app.config import get_settings  # 临时修改模型维度供错误场景测试。
from app.db import engine  # 使用测试夹具绑定的隔离 schema。
from app.models import DocumentChunk  # 直接验证候选版没有激活。
from app.search import EmbeddingFailure, VECTOR_DIMENSIONS, VolcEmbeddings  # 测试真实适配器的受控错误、请求格式与固定维度。
from test_sku_decisions import login  # 复用真实登录与 CSRF 头。


def test_volc_multimodal_embedding_protocol(monkeypatch):  # 不联网核对文本输入与响应对象的真实协议。
    requests = []  # 只记录内存 HTTP 替身所收到的请求。
    def respond(request: httpx.Request) -> httpx.Response:  # 模拟多模态向量接口正常返回。
        requests.append(request)  # 用请求对象检查发出的真实负载。
        return httpx.Response(200, json={"data": {"embedding": [1.0] + [0.0] * (VECTOR_DIMENSIONS - 1)}})  # 提供合法非零 1024 维向量。
    original_client = httpx.Client  # 防止 monkeypatch 后构造递归调用。
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs))  # 只替换向量请求的网络传输。
    settings = SimpleNamespace(embedding_url="https://example.invalid/api/v3/embeddings/multimodal", embedding_model="configured-model", embedding_api_key="TEST_KEY", embedding_timeout_seconds=2, embedding_dimensions=VECTOR_DIMENSIONS)  # 测试不读取真实凭据。
    assert len(VolcEmbeddings(settings).embed("交期变动")) == VECTOR_DIMENSIONS  # 通过适配器校验向量维度。
    assert requests[0].url == settings.embedding_url and requests[0].headers["authorization"] == "Bearer TEST_KEY"  # 密钥仅进入授权请求头。
    assert json.loads(requests[0].content) == {"model": "configured-model", "input": [{"type": "text", "text": "交期变动"}], "dimensions": VECTOR_DIMENSIONS}  # 请求体完全符合多模态文本协议。
    def wrong_dimensions(request: httpx.Request) -> httpx.Response:  # 模拟供应商忽略请求维度的情况。
        return httpx.Response(200, json={"data": {"embedding": [1.0, 2.0]}})  # 不匹配数据库列宽。
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(wrong_dimensions), **kwargs))  # 用第二个替身检查边界。
    try:  # 直接检查适配器能否拒绝异常维度。
        VolcEmbeddings(settings).embed("交期变动")  # 不允许写入两维向量。
        assert False, "必须拒绝维度不匹配"  # 未拒绝说明校验失效。
    except EmbeddingFailure as error:  # 只允许稳定的业务错误。
        assert str(error) == "向量维度不匹配"  # 不暴露第三方响应。


class FakeEmbeddings:  # 可控替身只为自动测试，不冒充真实模型。
    def __init__(self) -> None:  # 为故障场景保存替身行为。
        self.mode = "ok"  # 正常时根据输入返回确定向量。
        self.on_embed = None  # 可在向量化中模拟并发编辑。

    def embed(self, value: str) -> list[float]:  # 生成用于 pgvector 真实距离计算的确定向量。
        if self.on_embed is not None and "交期新规则" in value:  # 仅在本例目标片段上模拟编辑，避免其他测试留下的资料抢先触发。
            callback, self.on_embed = self.on_embed, None  # 每轮只运行一次回调。
            callback()  # 模拟另一个会话修改资料。
        if self.mode == "timeout":  # 控制外部超时失败。
            raise EmbeddingFailure("向量模型请求失败或超时")  # 不含密钥。
        if self.mode == "dimension":  # 控制维度不足的模型返回。
            return [1.0]  # 不可能写入 1024 维列。
        vector = [0.0] * VECTOR_DIMENSIONS  # 固定列宽以便 PostgreSQL 验证。
        if "修订正文" in value or "再修订" in value or "旧版" in value:  # 其他测试的历史资料不应挤占语义结果。
            vector[3] = 1.0  # 使它们与本例问题保持不同语义空间。
        elif "退货" in value or "紫色" in value:  # 不相关问题与资料的语义必须足够远。
            vector[2] = 1.0  # 让无命中测试稳定。
        elif "L-204" in value or "编号" in value:  # 精确政策编号映射到独立语义空间。
            vector[1] = 1.0  # 词项召回负责检索真实编号。
        else:  # 中文同义表述使用邻近向量模拟语义召回。
            vector[0] = 1.0  # 检索距离由真实 pgvector 计算。
        return vector  # 不依赖真实网络。


def add_document(client: TestClient, headers: dict, content: str) -> dict:  # 通过真实编辑接口创建资料。
    response = client.post("/api/documents", headers=headers, json={"category": "replenishment_policy", "title": "政策依据", "content": content})  # 所有数据来自允许的 Markdown。
    assert response.status_code == 200, response.text  # 未成功登记不得继续构建。
    return response.json()["data"]  # 返回真实资料编号。


def rebuild(client: TestClient, headers: dict) -> dict:
    response = client.post("/api/documents/reindex", headers=headers)
    assert response.status_code == 200, response.text
    task_id = response.json()["data"]["id"]
    from app.search import drain_builds
    drain_builds(client.app.state.embedding_provider, get_settings().embedding_dimensions)
    result = client.get(f"/api/documents/reindex/{task_id}")
    assert result.status_code == 200, result.text
    return result.json()["data"]


def test_hybrid_rebuild_version_failure_and_auth(client: TestClient, tmp_path: Path):  # 验证全部检索状态与版本安全边界。
    settings = get_settings()  # 使用测试应用同一配置对象。
    previous_root = settings.document_dir  # 结束后恢复资料目录。
    settings.document_dir = tmp_path / "knowledge"  # 避免污染实际业务资料。
    fake = FakeEmbeddings()  # 自动测试使用可控向量替身。
    client.app.state.embedding_provider = fake  # 为当前应用实例注入替身。
    try:  # 确保临时配置在断言失败时也能恢复。
        headers = login(client)  # 获取有效会话和 CSRF 令牌。
        assert client.get("/api/documents/search", params={"q": "交期变动"}).json()["data"]["items"] == []  # 无真实片段时无论是否有旧模拟指针都不得伪造依据。
        with TestClient(client.app, base_url="http://localhost:8000") as anonymous:  # 使用匿名 cookie 容器。
            assert anonymous.get("/api/documents/search", params={"q": "交期变动"}).status_code == 401  # 检索仅对登录用户开放。
            assert anonymous.get("/api/documents/reindex/1").status_code == 401  # 状态也受保护。
            assert anonymous.post("/api/documents/reindex", headers={"Origin": "http://localhost:8000"}).status_code == 401  # 匿名不得触发。
        assert client.post("/api/documents/reindex", headers={"Origin": "http://localhost:8000"}).status_code == 403  # 有 cookie 无 CSRF 仍被拒绝。
        row = add_document(client, headers, "# 补货政策\n交期变动须人工复核。\n\n# 约束\n政策编号 L-204 必须核对供应商。")  # 两段保留不同标题和位置。
        task = rebuild(client, headers)  # 替身生成实际数据库向量列。
        assert task["status"] == "updated" and task["completed_count"] == task["document_count"]  # 全部资料完成后才激活。
        current = client.get(f"/api/documents/{row['id']}").json()["data"]  # 读取文档索引状态。
        assert current["index_status"] == "updated" and current["active_index_version"] == 1  # 版本指向已完成分片。
        synonym = client.get("/api/documents/search", params={"q": "供应延误如何处理"}).json()["data"]  # 语义同义问法不必复述原文。
        assert synonym["status"] == "ok" and any(item["content"] == "交期变动须人工复核。" for item in synonym["items"]), synonym  # 语义命中返回真实原文。
        code = client.get("/api/documents/search", params={"q": "L-204"}).json()["data"]  # 精确编号通过词项召回。
        assert code["status"] == "ok" and any("L-204" in item["content"] and item["heading"] == "约束" and item["position"] == 2 for item in code["items"])  # 位置与标题可引用。
        assert all(item["document_id"] == row["id"] and item["index_version"] == 1 and item["title"] == "政策依据" for item in code["items"])  # 来源及版本真实。
        assert client.get("/api/documents/search", params={"q": "紫色退货"}).json()["data"] == {"status": "no_evidence", "items": []}  # 不相关问题无虚假引用。
        changed = client.put(f"/api/documents/{row['id']}", headers=headers, json={"content": "# 补货政策\n交期变动须人工复核。\n\n# 约束\n政策编号 L-205 必须核对供应商。"}).json()["data"]  # 编辑不自动切换。
        assert changed["index_status"] == "queued" and changed["active_index_version"] == 1
        assert client.get("/api/documents/search", params={"q": "L-204"}).json()["data"]["items"] == []
        fake.mode = "dimension"  # 模拟配置模型返回错误维度。
        assert rebuild(client, headers)["status"] == "failed"  # 候选构建失败可查。
        failed = client.get(f"/api/documents/{row['id']}").json()["data"]  # 检查失败文档状态。
        assert failed["active_index_version"] == 1 and failed["index_status"] == "failed" and failed["index_error"] == "向量维度不匹配"  # 不激活新片段。
        fake.mode = "ok"  # 恢复查询模型以验证旧版可用。
        assert client.get("/api/documents/search", params={"q": "L-204"}).json()["data"]["items"] == []
        fake.mode = "timeout"  # 模拟向量 API 超时。
        assert rebuild(client, headers)["error"] == "向量模型请求失败或超时"  # 仅暴露受控错误。
        fake.mode = "ok"  # 恢复替身以完成新版本。
        assert rebuild(client, headers)["status"] == "updated"  # 完整重建后原子切换。
        assert client.get(f"/api/documents/{row['id']}").json()["data"]["active_index_version"] == 2  # 新版完成后才更新指针。
        result = client.get("/api/documents/search", params={"q": "L-205"}).json()["data"]  # 新引用应反映修改。
        assert result["status"] == "ok" and any(item["content"].endswith("L-205 必须核对供应商。") and item["text_version"] == 2 for item in result["items"])  # 返回真实新版本。
        assert client.get("/api/documents/search", params={"q": "L-204"}).json()["data"] == {"status": "no_evidence", "items": []}  # 旧编号不能因旧分片泄漏。
        assert any("L-205" in item["content"] for item in client.get("/api/documents/search", params={"q": "l-205"}).json()["data"]["items"])  # 编号匹配不依赖大小写。
        with Session(engine) as db:  # 查看数据库里保留的历史分片。
            assert len(db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == row["id"])).all()) == 4  # 新旧各两段且只有新版可检索。
    finally:  # 即使失败也还原共享测试配置。
        settings.document_dir = previous_root  # 其他测试不会指向临时目录。


def test_edit_during_build_preserves_old_index(client: TestClient, tmp_path: Path):  # 构建期间资料更新时不可激活过期快照。
    settings = get_settings()  # 获取当前服务配置。
    previous_root = settings.document_dir  # 测试后恢复资料目录。
    settings.document_dir = tmp_path / "knowledge"  # 本轮编辑只写临时原文。
    fake = FakeEmbeddings()  # 控制向量化发生时的编辑。
    client.app.state.embedding_provider = fake  # 不联网，使用同一可控替身。
    try:  # 保证目录配置在断言失败时恢复。
        headers = login(client)  # 登录并拿到有效防伪令牌。
        row = add_document(client, headers, "# 交期\n交期旧规则须复核。")  # 首次构建得到版本一。
        assert rebuild(client, headers)["status"] == "updated"  # 验证旧索引已经可查询。
        pending = client.put(f"/api/documents/{row['id']}", headers=headers, json={"content": "# 交期\n交期新规则须复核。"}).json()["data"]  # 修改后进入待重建。
        assert pending["active_index_version"] == 1
        def edit_again() -> None:  # 模拟网络调用未完成时并发编辑。
            building = client.get(f"/api/documents/{row['id']}").json()["data"]  # 读接口仍可访问旧版。
            assert building["index_status"] == "building" and building["active_index_version"] == 1
            old = client.get("/api/documents/search", params={"q": "交期新规则"}).json()["data"]
            assert all(item["document_id"] != row["id"] for item in old["items"])
            response = client.put(f"/api/documents/{row['id']}", headers=headers, json={"content": "# 交期\n交期最终规则须复核。"})  # 通过真实文件和数据库编辑流程修改正文。
            assert response.status_code == 200, response.text  # 编辑必须成功。
        fake.on_embed = edit_again  # 下一轮首次嵌入时修改版本。
        task = rebuild(client, headers)  # 新快照只能在末尾检查时发现变化。
        assert task["status"] == "failed", task
        from app.search import drain_builds
        drain_builds(fake, settings.embedding_dimensions)
        current = client.get(f"/api/documents/{row['id']}").json()["data"]
        assert current["text_version"] == 3 and current["index_status"] == "updated" and current["active_index_version"] == 3
        result = client.get("/api/documents/search", params={"q": "交期旧规则"}).json()["data"]
        assert all(item["text_version"] == 3 for item in result["items"] if item["document_id"] == row["id"])
    finally:  # 清理本轮测试配置。
        settings.document_dir = previous_root  # 后续测试使用原始目录。



def test_config_dimension_and_adapter_redaction(client: TestClient, tmp_path: Path, monkeypatch):  # 验证错误配置与第三方敏感响应的隔离。
    settings = get_settings()  # 获取应用所用的配置。
    previous_root = settings.document_dir  # 保存资料目录。
    previous_dimensions = settings.embedding_dimensions  # 保存固定维度配置。
    previous_url = settings.embedding_url  # 保存实际配置避免测试改变用户环境。
    previous_model = settings.embedding_model  # 保存实际模型标识。
    previous_key = settings.embedding_api_key  # 保存原本密钥且绝不打印。
    settings.document_dir = tmp_path / "knowledge"  # 不触及其他测试的原文。
    try:  # 配置在测试结束后恢复。
        headers = login(client)  # 真实身份与 CSRF 校验。
        add_document(client, headers, "# 标题\n交期变动须核对。")  # 准备一篇未索引的资料。
        settings.embedding_dimensions = 5  # 模拟新模型维度未迁移数据库列。
        assert client.post("/api/documents/reindex", headers=headers).status_code == 422  # 禁止开始错误构建。
        assert client.get("/api/documents/search", params={"q": "交期变动"}).json()["data"]["status"] in {"unbuilt", "embedding_unavailable"}  # 有旧模拟指针则报不可用，否则报告未建。
        settings.embedding_dimensions = previous_dimensions  # 恢复正确配置以运行适配器测试。
        settings.embedding_url = "http://localhost:9999/embeddings"  # 测试 HTTP 端点仅通过请求替身访问。
        settings.embedding_model = "configured-embedding"  # 验证模型标识是外部配置。
        settings.embedding_api_key = "PRIVATE_API_KEY"  # 哨兵密钥不可出现于错误。
        def fake_post(self, url, **kwargs):  # 仅拦截真实向量端点的客户端请求。
            if str(url) == settings.embedding_url:  # 第三方错误体含敏感信息。
                raise httpx.TimeoutException("PRIVATE_API_KEY")  # 测试真实错误抹除。
            return original_post(self, url, **kwargs)  # TestClient 登录和重建仍应正常工作。
        original_post = httpx.Client.post  # 保留测试客户端原始 HTTP 入口。
        monkeypatch.setattr(httpx.Client, "post", fake_post)  # 禁止向量请求实际联网。
        try:  # 私密设置只在此测试内生效。
            response = rebuild(client, headers)  # 读取完整任务状态检查敏感内容。
            assert response["error"] == "向量模型请求失败或超时" and "PRIVATE_API_KEY" not in str(response)  # 响应不回显密钥。
        finally:  # 清理敏感哨兵配置。
            settings.embedding_url = previous_url  # 恢复原始端点配置。
            settings.embedding_model = previous_model  # 恢复原始模型标识。
            settings.embedding_api_key = previous_key  # 恢复原始密钥而不输出内容。
    finally:  # 恢复数据库维度与目录。
        settings.embedding_dimensions = previous_dimensions  # 其他测试维度一致。
        settings.embedding_url = previous_url  # 即使断言失败也恢复第三方端点。
        settings.embedding_model = previous_model  # 即使断言失败也恢复模型标识。
        settings.embedding_api_key = previous_key  # 恢复原本密钥且不输出。
        settings.document_dir = previous_root  # 目录回到原本配置。
