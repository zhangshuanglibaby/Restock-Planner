"""以仓库内真实样例文件串联业务、AI 替身及授权 MCP 的接口验收。"""  # 不连接外部模型，也不写开发数据库。
import io  # 每次上传重新打开四份 CSV 的字节流。
import json  # 解析 SSE 事件中的结构化数据。
from pathlib import Path  # 精确定位可编辑的样例资料与 CSV。
import anyio  # 用正式 stdio 客户端驱动本地 MCP 子进程。
from fastapi.testclient import TestClient  # 所有业务步骤均经过真实 HTTP 接口。
from sqlalchemy import delete, select  # 恢复共用测试 schema 中的资料索引状态。
from app.config import get_settings  # 让演示资料原文隔离到本测试临时目录。
from app.db import SessionLocal  # 只在收尾时清理本测试创建的文档。
from app.models import Document, DocumentChunk  # 定向删除本轮新增的资料与分片。
from test_chat import events  # 用现有解析器检查流事件而非伪造完成状态。
from test_mcp import connect, text_result, ticket  # 通过官方 MCP 客户端检查与 HTTP 的数据一致性。
from test_search import FakeEmbeddings, rebuild  # 只替换网络向量服务，仍使用真正的 pgvector 索引。
from test_sku_decisions import login  # 复用受保护登录和同源防伪请求头。


ROOT = Path(__file__).resolve().parents[1] / "examples"  # 样例文件归项目管理，不依赖当前工作目录。
FILES = ("skus.csv", "daily_sales.csv", "inventory.csv", "suppliers.csv")  # 样例夹具只上传四份业务文件。
SOURCES = (("replenishment_policy", "01-补货政策.md"), ("supplier_constraints", "02-供应商交期与约束.md"), ("size_rules", "03-尺码与款式运营规则.md"), ("exception_handling", "04-异常处理说明.md"))  # 四类资料各使用自己的类别。


class ContextualModel:  # 测试替身输出规则解释，不依赖 SKU 决策数值。
    def __init__(self) -> None:  # 初始化可控故障开关。
        self.fail = False  # 正常时完整输出一条可核验的解释。
    def stream(self, system: str, user: str):  # 保持实际聊天适配器的增量接口。
        if self.fail:  # 模拟真实模型不可用或提前断流。
            raise RuntimeError("演示模型不可用")  # 工作流须返回 error 而不伪装 done。
        assert "decision" not in user and "recommendation_units" not in user, user  # 规则解释不得喂入 SKU 决策。
        assert '"search_status"' in user, user  # 仍应看到本轮检索状态。
        yield "这是按业务资料给出的规则说明。无充分资料依据。"  # 无命中时保留必填声明。


def submit_files(client: TestClient, headers: dict, directory: Path, *, changed: bool = False, path: str = "/api/import-batches") -> dict:  # 复用真实四文件上传流程。
    files = {}  # 每次请求创建独立的文件流以免指针停在末尾。
    for name in FILES:  # 文件字段与磁盘文件名保持完全一致。
        content = (directory / name).read_bytes()  # 不跳过导入解析和跨文件校验。
        if changed and name == "inventory.csv":  # 只改库存，证明建议并非由 SKU 编号硬编码。
            assert content.count(b"DEMO-T01,8\n") == 1  # 精确定位要修改的一行并防止误改别的 SKU。
            content = content.replace(b"DEMO-T01,8\n", b"DEMO-T01,20\n")  # 新批次仍保留旧批次的原始文件。
        files[name] = (name, io.BytesIO(content), "text/csv")  # 使用与真实浏览器相同的 multipart 上传。
    metadata = {"name": "修改库存后的构造批次" if changed else "项目构造样例", "as_of_date": "2026-11-19"}  # v5 批次只需要名称和基准日。
    response = client.post(path, headers=headers, data=metadata, files=files)  # 所有样例统一使用三列供应商契约。
    assert response.status_code == 200, response.text  # 如上传被拒绝先显示原始接口错误。
    return response.json()["data"]  # 预检和导入都只返回各自的业务数据。


def test_example_files_and_full_backend_flow(client: TestClient, tmp_path: Path):  # 同一真实会话贯穿成功、故障与版本隔离。
    settings = get_settings()  # 保存其他用例使用的资料存储路径。
    previous_dir = settings.document_dir  # 测试结束必须恢复全局配置。
    settings.document_dir = tmp_path / "documents"  # 不修改服务默认资料目录中的文件。
    created = []  # 仅回收本轮 API 创建的资料。
    with SessionLocal() as db:  # 既有测试资料可能已经具有活跃索引。
        previous_indexes = {row.id: (row.active_index_version, row.index_status, row.index_error) for row in db.scalars(select(Document)).all()}  # 收尾时恢复其他资料指针。
    try:  # 断言失败仍归还共享资料环境。
        headers = login(client)  # 获取服务签发的 cookie 与 CSRF。
        assert client.get("/api/auth/me").status_code == 200  # 登录后的读取不依赖模型服务。
        sample = ROOT / "sample"  # 从仓库提供的 CSV 而不是测试内固定字符串导入。
        assert submit_files(client, headers, sample, path="/api/import-batches/validate")["valid"] is True  # 预检完整通过且不写库。
        old = submit_files(client, headers, sample)["batch_id"]  # 第一批自动成为当前批次。
        listed = client.get(f"/api/batches/{old}/skus").json()["data"]["items"]  # 列表按风险而非样例行序排列。
        risks = {item["risk"] for item in listed}  # 一次检验全部五类真实风险。
        assert len(listed) == 15 and risks == {"存在断货风险", "库存偏紧", "需要补货", "均值参考性弱", "需人工核查"}  # v5 样例覆盖全部五类运营风险。
        detail = client.get(f"/api/batches/{old}/skus/DEMO-T01").json()["data"]  # 取得第一批的计划日计算快照。
        assert detail["rule_version"] == "5"  # 三列供应商统一使用备货目标规则。
        assert (detail["lead_time_days"], detail["stock_days"], detail["target_days"]) == (6, 7, 13)  # 备货目标期为交期加七天。
        assert detail["risk"] == "存在断货风险" and detail["recommendation_units"] == 18  # 日均两件、库存八件，目标二十六件缺十八件。
        assert next(item for item in listed if item["sku_code"] == "DEMO-T01") == detail  # 列表和详情共用同一业务依据。
        review = client.post(f"/api/batches/{old}/skus/DEMO-T01/reviews", headers={**headers, "Idempotency-Key": "full-chain-old-review"}, json={"action": "confirm"})  # 复核只追加独立记录。
        assert review.status_code == 200 and review.json()["data"]["original_units"] == 18  # 系统建议在提交时重新计算。
        assert client.get("/api/reviews", params={"batch_id": old, "sku_code": "DEMO-T01"}).json()["meta"]["total"] == 1  # 复核历史可按批次筛选。
        assert client.get("/api/reviews/export", params={"batch_id": old, "sku_code": "DEMO-T01"}).content.startswith(b"\xef\xbb\xbf")  # 导出是 UTF-8 BOM 的复核结果。
        client.app.state.embedding_provider = FakeEmbeddings()  # 测试不消耗真实向量服务额度。
        model = ContextualModel()  # 输出规则解释，不读取 SKU 决策。
        client.app.state.chat_model = model  # 业务计算和持久化工作流保持真实实现。
        for category, filename in SOURCES:  # 四类构造资料逐一走受保护的创建接口。
            body = (ROOT / "knowledge_sources" / filename).read_text(encoding="utf-8")  # 原文可以在磁盘独立编辑。
            response = client.post("/api/documents", headers=headers, json={"category": category, "title": filename.removesuffix(".md"), "content": body})  # 不直接在数据库写资料。
            assert response.status_code == 200, response.text  # 校验业务类别及原文格式。
            created.append(response.json()["data"]["id"])  # 后续通过 ID 修改与清理。
        assert rebuild(client, headers)["status"] == "updated"  # 真正写入分片并激活第一版索引。
        question = "目标期末当天到货如何处理？"  # 检索问题只用于查当前已激活的资料。
        lookup = client.get("/api/documents/search", params={"q": question}).json()["data"]  # 读取新建索引的来源与版本。
        assert lookup["status"] == "ok" and any(item["document_id"] == created[0] for item in lookup["items"])  # 引用来自真实分片而非预制文本。
        first = client.post(f"/api/batches/{old}/skus/DEMO-T01/chat/stream", headers=headers, json={"question": question})  # 启动第一轮持久对话。
        first_events = events(first)  # 解析真实 SSE 流里的各阶段。
        assert first_events[-1][0] == "done" and any(name == "delta" for name, _ in first_events)  # 可控模型成功且确实逐句生成。
        assert any(item["document_id"] == created[0] for item in first_events[-2][1]["items"])  # 最终引用是当轮检索命中。
        first_history = client.get(f"/api/batches/{old}/skus/DEMO-T01/conversations").json()["data"]["items"][0]  # 历史保存回答及引用快照。
        assert first_history["status"] == "completed" and first_history["references"] == first_events[-2][1]["items"]  # 旧回答不依赖日后索引状态。
        original_policy = (ROOT / "knowledge_sources" / SOURCES[0][1]).read_text(encoding="utf-8")  # 读取当前政策原文。
        edited = original_policy.replace("系统不读取在途", "系统始终不读取在途")  # 修改与当前检索问题相关的政策文字。
        assert edited != original_policy  # 确保资料真的变化。
        updated = client.put(f"/api/documents/{created[0]}", headers=headers, json={"content": edited}).json()["data"]  # 新正文尚未等于已激活索引。
        assert updated["text_version"] == 2 and updated["active_index_version"] == 1  # 编辑不会抢先替换旧引用。
        assert rebuild(client, headers)["status"] == "updated"  # 完成向量重建后新版本才可被检索。
        later = client.get("/api/documents/search", params={"q": question}).json()["data"]["items"]  # 读取当前激活分片。
        assert any(item["document_id"] == created[0] and item["index_version"] == 2 for item in later)  # 新检索命中新版，不依赖分块排序。
        with SessionLocal() as db:
            assert any("系统始终不读取在途" in chunk.content for chunk in db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == created[0], DocumentChunk.text_version == 2)))  # 新索引确实含更新内容。
        after = events(client.post(f"/api/batches/{old}/skus/DEMO-T01/chat/stream", headers=headers, json={"question": question}))  # 同一目标再次获取当前索引。
        assert after[-1][0] == "done" and any(item["document_id"] == created[0] and item["index_version"] == 2 for item in after[-2][1]["items"])  # 新回答引用新版。
        assert client.get(f"/api/batches/{old}/skus/DEMO-T01/conversations").json()["data"]["items"][1] == first_history  # 历史旧版引用未被重写。
        run = client.post("/api/engineering/evaluations", headers=headers, json={"batch_id": old, "sku_code": "DEMO-T01"})  # 管理员运行同一只读图的固定问题组。
        assert run.status_code == 200, run.text  # 后台任务结束后可读取持久化结果。
        evaluated = client.get(f"/api/engineering/evaluations/{run.json()['data']['id']}").json()["data"]  # 按运行 ID 取逐例事实。
        assert evaluated["status"] == "completed" and all(case["status"] == "passed" for case in evaluated["items"])  # 动态模型不会按案例编号硬编码答案。
        assert all(client.get(f"/api/engineering/ai-runs/{case['ai_request_id']}").status_code == 200 for case in evaluated["items"])  # 逐例关联真实工程诊断。
        model.fail = True  # 模拟通用模型故障，检查业务接口独立性。
        failed = events(client.post(f"/api/batches/{old}/skus/DEMO-T01/chat/stream", headers=headers, json={"question": question}))  # 故障仍需留下失败历史。
        assert failed[-1][0] == "error" and not any(name == "done" for name, _ in failed)  # 模型失败不返回固定兜底答案。
        assert client.get(f"/api/batches/{old}/skus/DEMO-T01").json()["data"]["recommendation_units"] == 18  # 非 AI 计算继续可用。
        assert client.get("/api/reviews/export", params={"batch_id": old}).status_code == 200  # 模型故障不会影响导出。
        changed = submit_files(client, headers, sample, changed=True)["batch_id"]  # 四份文件只改一行库存再导入新批次。
        new_detail = client.get(f"/api/batches/{changed}/skus/DEMO-T01").json()["data"]  # 相同 SKU 的新值只能来自新数据。
        assert new_detail["risk"] == "需要补货" and new_detail["recommendation_units"] == 6  # 库存二十件足够覆盖交期，但仍需补足七天备货目标。
        assert client.get(f"/api/batches/{old}/skus/DEMO-T01").json()["data"] == detail | {"review_status": "已确认", "latest_review": review.json()["data"], "review_history": [review.json()["data"]]}  # 旧批次的计算和复核不受新批影响。
        assert client.get(f"/api/batches/{changed}/skus/DEMO-T01/conversations").json()["meta"]["total"] == 0  # 新批次不继承旧对话。
        assert client.put("/api/import-batches/current", headers=headers, json={"batch_id": old}).json()["data"]["current_batch_id"] == old  # 回切当前指针不改变显式历史查询。
        assert client.get(f"/api/batches/{changed}/skus/DEMO-T01").json()["data"] == new_detail  # 新批次仍按其独立数据计算。
        names, results = anyio.run(connect, ticket(client, tmp_path / "mcp-session"), [("sku_detail", {"batch_id": old, "sku_code": "DEMO-T01"}), ("review_history", {"batch_id": old, "sku_code": "DEMO-T01"}), ("policy_search", {"q": question})])  # 真正执行本地授权 stdio 协议。
        assert names == ["sku_detail", "review_history", "policy_search"] and all(not item.isError for item in results)  # MCP 仅开放三个只读工具。
        assert text_result(results[0])["data"] == client.get(f"/api/batches/{old}/skus/DEMO-T01").json()["data"]  # 决策与 HTTP 完全一致。
        assert text_result(results[1])["data"] == client.get("/api/reviews", params={"batch_id": old, "sku_code": "DEMO-T01"}).json()["data"]  # 复核与 HTTP 同源。
        mcp_search = text_result(results[2])["data"]  # MCP 检索也必须只返回已激活资料的真实来源。
        http_search = client.get("/api/documents/search", params={"q": question}).json()["data"]  # 独立 HTTP 查询可能因语义等距出现不同并列顺序。
        assert mcp_search["status"] == http_search["status"] == "ok"  # 两种协议的检索状态一致。
        assert next(item for item in mcp_search["items"] if item["document_id"] == created[0] and item["index_version"] == 2) in http_search["items"]  # 同一个关键命中片段的正文、标题和版本均由 HTTP 证实。
        assert any(item["document_id"] == created[0] and item["index_version"] == 2 for item in mcp_search["items"])  # 两种协议都看到新激活的政策版本。
        with TestClient(client.app, base_url="http://localhost:8000") as anonymous:  # 独立 cookie 容器不能读取受保护资源。
            assert anonymous.get(f"/api/batches/{old}/skus/DEMO-T01").status_code == 401  # 业务详情拒绝匿名读取。
            assert anonymous.get("/api/engineering/ai-runs").status_code == 401  # 工程运行记录同样受保护。
    finally:  # 不依赖测试顺序，移除本测试新增的文档分片。
        with SessionLocal.begin() as db:  # ORM 删除被其他记录引用的资料前先处理分片。
            for row in db.scalars(select(Document).where(Document.id.in_(previous_indexes))).all():  # 原有资料不删除。
                row.active_index_version, row.index_status, row.index_error = previous_indexes[row.id]  # 恢复此前活跃指针。
            for document_id in created:  # 只清理由本轮 HTTP 接口创建的资料。
                db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))  # 避免孤立的向量分片。
                db.execute(delete(Document).where(Document.id == document_id))  # 不影响其他测试建立的资料。
        settings.document_dir = previous_dir  # 其他用例继续使用原来的资料目录。
