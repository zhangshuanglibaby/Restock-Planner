"""通过实际工程接口验收评测持久化、失败判定及运营会话隔离。"""  # 外部模型使用可控替身。
from datetime import datetime, timedelta, timezone  # 构造过期运行和人工复核时间。
from pathlib import Path  # 将资料变更限定在当前测试的临时目录。
from time import sleep  # 让可控模型模拟超过整轮时限的阻塞。
from fastapi.testclient import TestClient  # 通过真实 HTTP 路由测试授权和响应。
from sqlalchemy import delete, func, select  # 清理本轮资料并比较运营消息数。
from app.models import Document, DocumentChunk  # 清理资料变更测试新增的真实分片。
from app.config import get_settings  # 缩短受控超时测试的整轮期限。
from app.db import SessionLocal  # 只在特殊超时准备时读取测试数据库。
from app.evaluations import grade  # 单独核对伪造引用不会通过客观判定。
from app.models import ChatMessage, EvaluationRun, User  # 核对独立存储和角色限制。
from test_search import FakeEmbeddings, add_document, rebuild  # 替身向量仍通过真实重建和检索流程。
from test_sku_decisions import login, upload  # 复用真实四文件导入和登录。
class ControlledModel:  # 模拟完整回答或客观失败而不替换问答工作流。
    def __init__(self, answer: str = "参考补货量按交期加备货目标计算。无充分资料依据。") -> None:  # 默认给出规则解释。
        self.answer = answer  # 可切换文案或故障场景。
        self.calls: list[str] = []  # 观察每例真实模型调用。
    def stream(self, system: str, user: str):  # 接口与现有可控聊天模型一致。
        self.calls.append(user)  # 记录当轮提示词。
        yield self.answer  # 工作流负责资料不足声明及引用核验。
def trigger(client: TestClient, headers: dict, batch: int, sku: str = "S") -> dict:  # 由管理员运行固定问题组。
    response = client.post("/api/engineering/evaluations", headers=headers, json={"batch_id": batch, "sku_code": sku})  # 通过受保护接口触发后台任务。
    assert response.status_code == 200, response.text  # TestClient 等待后台任务结束后返回。
    return response.json()["data"]  # 取得数据库分配的运行 ID。
def detail(client: TestClient, run_id: int) -> dict:  # 只用受保护详情读取逐例结果。
    response = client.get(f"/api/engineering/evaluations/{run_id}")  # 默认第一页包含三例。
    assert response.status_code == 200, response.text  # 运行必须持久可查。
    return response.json()["data"]  # 返回实际评分、模型输出和版本。
def test_run_persists_checks_and_does_not_touch_operational_history(client: TestClient):  # 成功案例都有真实答案和关联请求。
    headers = login(client)  # 取得会话及 CSRF。
    batch = upload(client, headers)  # 当前 SKU 可计算建议二十四件。
    client.app.state.embedding_provider = FakeEmbeddings()  # 不联网检索。
    model = ControlledModel()  # 仅替代外部通用模型。
    client.app.state.chat_model = model  # 运行真正的只读 LangGraph。
    with SessionLocal() as db:  # 记住已有运营对话数。
        before = db.scalar(select(func.count()).select_from(ChatMessage))  # 评测不得产生运营消息。
    started = trigger(client, headers, batch)  # 真实接口返回运行编号。
    result = detail(client, started["id"])  # 通过第二个 GET 获取数据库结果。
    assert result["status"] == "completed" and len(result["items"]) == 3  # 固定问题组均通过。
    assert len(model.calls) == 3 and all("recommendation_units" not in prompt and "decision" not in prompt for prompt in model.calls)  # 规则解释图不喂入 SKU 决策。
    assert all(item["status"] == "passed" and item["answer"] == model.answer and all(item["checks"].values()) for item in result["items"])  # 没有硬编码生产答案。
    assert all(item["latency_ms"] >= 0 and item["ai_request_id"] and item["model"] and item["prompt_version"] for item in result["items"])  # 每例保存耗时和版本。
    assert all(client.get(f"/api/engineering/ai-runs/{item['ai_request_id']}").status_code == 200 for item in result["items"])  # 每例请求都可关联真实诊断。
    assert client.get(f"/api/batches/{batch}/skus/S/conversations").json()["meta"]["total"] == 0  # 工程记录不进入运营会话。
    with SessionLocal() as db:  # 对照评测前后运营消息总数。
        assert db.scalar(select(func.count()).select_from(ChatMessage)) == before  # 不在其他批次暗中写消息。
    page = client.get("/api/engineering/evaluations", params={"page": 1, "page_size": 1}).json()  # 列表按数据库运行翻页。
    assert page["meta"]["total"] >= 1 and page["data"]["items"][0]["id"] == started["id"]  # 最新运行可查询。
    assert client.get(f"/api/engineering/evaluations/{started['id']}", params={"page": 2, "page_size": 2}).json()["meta"]["total"] == 3  # 逐例详情也分页。
    assert client.get(f"/api/engineering/evaluations/{started['id']}", params={"page": 0}).status_code == 422  # 拒绝非法分页。
    assert client.get("/api/engineering/evaluations/99999999").status_code == 404  # 不存在 ID 不回退。
    from app.main import create_app  # 用新的应用实例验证数据持久性。
    with TestClient(create_app(), base_url="http://localhost:8000") as restarted:  # 新实例没有原应用内存。
        login(restarted)  # 新会话仍可读取 PostgreSQL 结果。
        assert detail(restarted, started["id"])["items"] == result["items"]  # 回答、引用和结果保持原样。
def test_objective_failure_and_manual_review(client: TestClient):  # 错误建议、服务错误不能判通过。
    headers = login(client)  # 认证管理员。
    batch = upload(client, headers)  # 系统真实建议二十四件。
    client.app.state.embedding_provider = FakeEmbeddings()  # 检索不会请求外网。
    client.app.state.chat_model = ControlledModel("系统无法判断具体情况。")  # 无资料时省略必填声明。
    result = detail(client, trigger(client, headers, batch)["id"])  # 从 API 读取三次实际失败。
    assert result["status"] == "failed" and all(item["status"] == "failed" for item in result["items"])  # 缺资料声明不能判成功。
    assert all(item["checks"]["workflow_completed"] is False and item["error"] for item in result["items"])  # 工作流阻止发布未声明依据的回答。
    assert all(item["ai_request_id"] and client.get(f"/api/engineering/ai-runs/{item['ai_request_id']}").json()["data"]["status"] == "failed" for item in result["items"])  # 客观失败也不能在诊断里显示已完成。
    failed = result["items"][0]  # 只为失败案例写人工复核。
    response = client.put(f"/api/engineering/evaluations/{result['id']}/cases/{failed['case_id']}/review", headers=headers, json={"note": "人工确认：回答未说明缺少资料依据"})  # 提交人工结论。
    assert response.status_code == 200 and response.json()["data"]["status"] == "failed"  # 人工记录不覆盖自动失败。
    assert detail(client, result["id"])["items"][0]["review_note"] == "人工确认：回答未说明缺少资料依据"  # 重查可见复核内容。
    client.app.state.chat_model = ControlledModel("参考补货量按交期加备货目标计算。无充分资料依据。")  # 改为成功输出。
    success = detail(client, trigger(client, headers, batch)["id"])  # 同样问题组重新运行。
    assert client.put(f"/api/engineering/evaluations/{success['id']}/cases/recommendation/review", headers=headers, json={"note": "不应复核成功项"}).status_code == 409  # 成功项不允许标记失败复核。
def test_duplicate_running_timeout_and_permissions(client: TestClient):  # 多进程可见运行中状态及超时兜底。
    headers = login(client)  # 管理员建立合法目标。
    batch = upload(client, headers)  # 用真实批次保证目标存在。
    with SessionLocal.begin() as db:  # 模拟其他进程提交但尚未完成的运行。
        admin = db.scalar(select(User).where(User.username == "admin"))  # 取得真实操作者。
        running = EvaluationRun(batch_id=batch, started_by=admin.id, status="running", deadline_at=datetime.now(timezone.utc) + timedelta(minutes=1))  # 未超时运行阻止重入。
        db.add(running)  # 记录对所有应用实例可见。
        db.flush()  # 获取运行编号。
        running_id = running.id  # 供后续查询状态。
    assert client.post("/api/engineering/evaluations", headers=headers, json={"batch_id": batch, "sku_code": "S"}).status_code == 409  # 并发重复启动受数据库锁保护。
    with SessionLocal.begin() as db:  # 将原运行置为超过期限。
        db.get(EvaluationRun, running_id).deadline_at = datetime.now(timezone.utc) - timedelta(seconds=1)  # 模拟后台进程退出。
    assert detail(client, running_id)["status"] == "failed"  # 过期状态可经详情恢复。
    client.app.state.embedding_provider = FakeEmbeddings()  # 随后的真实任务不联网。
    client.app.state.chat_model = ControlledModel()  # 模型替身恢复可用。
    assert detail(client, trigger(client, headers, batch)["id"])["status"] == "completed"  # 过期后允许新运行。
    with TestClient(client.app, base_url="http://localhost:8000") as anonymous:  # 新客户端没有登录 cookie。
        assert anonymous.get("/api/engineering/evaluations").status_code == 401  # 匿名无法读取运行。
        assert anonymous.get(f"/api/engineering/evaluations/{running_id}").status_code == 401  # 匿名无法读取详情。
        assert anonymous.post("/api/engineering/evaluations", headers={"Origin": "http://localhost:8000"}, json={"batch_id": batch, "sku_code": "S"}).status_code == 401  # 匿名无法触发。
    assert client.post("/api/engineering/evaluations", headers={"Origin": "http://localhost:8000"}, json={"batch_id": batch, "sku_code": "S"}).status_code == 403  # 登录用户缺 CSRF 无法触发。
    with SessionLocal.begin() as db:  # 新建临时非管理员用户验证角色隔离。
        from app.security import password_hasher  # 用与真实登录相同的哈希算法。
        db.add(User(username="eval_reader", password_hash=password_hasher.hash("local-test"), role="viewer", is_active=True))  # 只在隔离测试库中添加用户。
    with TestClient(client.app, base_url="http://localhost:8000") as viewer:  # 不继承管理员 cookie。
        login_response = viewer.post("/api/auth/login", headers={"Origin": "http://localhost:8000"}, json={"username": "eval_reader", "password": "local-test"})  # 获取普通会话。
        assert login_response.status_code == 200  # 当前安全层允许预留角色登录。
        viewer_headers = {"Origin": "http://localhost:8000", "X-CSRF-Token": login_response.json()["data"]["csrf_token"]}  # 使用当前会话防伪令牌。
        assert viewer.get("/api/engineering/evaluations").status_code == 403  # 普通角色不能看评测列表。
        assert viewer.get(f"/api/engineering/evaluations/{running_id}").status_code == 403  # 普通角色不能看详情。
        assert viewer.post("/api/engineering/evaluations", headers=viewer_headers, json={"batch_id": batch, "sku_code": "S"}).status_code == 403  # 普通角色不能启动。

def test_reference_check_rejects_fabricated_or_changed_source():  # 客观判定不得只比较引用标题或用例编号。
    from types import SimpleNamespace  # 构造无需数据库的评分输入。
    hit = {"document_id": 1, "content": "实际政策", "index_version": 1}  # 假定当轮真实命中片段。
    forged = {"document_id": 1, "content": "编造政策", "index_version": 1}  # 相同来源 ID 但内容已改变。
    case = SimpleNamespace(expected_checks={"recommendation_units": 24, "must_state_recommendation": True})  # 数字满足正常预期。
    result = {"events": [("delta", {"text": "系统建议补货 24 件。"}), ("references", {"items": [forged]}), ("done", {})], "trace": {"status": "completed", "answer": "系统建议补货 24 件。", "references": [forged], "search_hits": [hit]}}  # 完成标记不能证明引用真实。
    status, checks, answer, references, error = grade(case, result)  # 只执行可复核检查。
    assert status == "failed" and checks["reference_from_hits"] is False  # 引用内容伪造明确失败。
    assert answer and references == [forged] and error  # 失败仍保留实际输出供工程分析。

def test_reindex_changes_future_citations_without_rewriting_previous_run(client: TestClient, tmp_path: Path):  # 同一组问题重新执行能比较实际引用版本。
    settings = get_settings()  # 仅为本轮测试指定受控 Markdown 目录。
    previous = settings.document_dir  # 结束时恢复其他用例的资料目录。
    settings.document_dir = tmp_path / "knowledge"  # 不写入项目真实业务资料。
    document_id = None  # 清理只涉及本轮新增的资料。
    prior_index = {}  # 重建其他测试资料后须恢复原先的活跃指针。
    client.app.state.embedding_provider = FakeEmbeddings()  # 两次重建均通过同一向量替身。
    client.app.state.chat_model = ControlledModel()  # 回答由模型替身提供，引用由工作流检索。
    with SessionLocal() as db:  # 保存此前资料的活跃索引状态。
        prior_index = {row.id: (row.active_index_version, row.index_status, row.index_error) for row in db.scalars(select(Document)).all()}  # 新重建不应改变其他测试的初始前提。
    try:  # 无论断言如何都恢复资料目录。
        headers = login(client)  # 编辑、重建和评测都使用同一管理员身份。
        batch = upload(client, headers)  # 固定评测的批次和 SKU。
        document = add_document(client, headers, "# 补货政策\n补货政策：交期变动须人工复核。")  # 第一版真实资料。
        document_id = document["id"]  # 固定清理目标。
        assert rebuild(client, headers)["status"] == "updated"  # 版本一已真实激活。
        first = detail(client, trigger(client, headers, batch)["id"])  # 运行固定三题。
        old = next(item for item in first["items"] if item["case_id"] == "policy")  # 保留第一轮原样快照。
        assert any(item["document_id"] == document_id and "人工复核" in item["content"] for item in old["references"])  # 引用确实命中旧原文。
        response = client.put(f"/api/documents/{document_id}", headers=headers, json={"content": "# 补货政策\n补货政策：交期变动须核对供应商。"})  # 修改政策正文。
        assert response.status_code == 200 and rebuild(client, headers)["status"] == "updated"  # 第二版索引已激活。
        later = detail(client, trigger(client, headers, batch)["id"])  # 重新运行相同问题组。
        new = next(item for item in later["items"] if item["case_id"] == "policy")  # 读取新版同一用例。
        assert old["question"] == new["question"] and old["expected_checks"] == new["expected_checks"]  # 题目和规则检查不变。
        assert old["index_version"][str(document_id)] != new["index_version"][str(document_id)]  # 版本变化可比较。
        assert any(item["document_id"] == document_id and "核对供应商" in item["content"] for item in new["references"])  # 引用确实来自新原文。
        assert detail(client, first["id"])["items"] == first["items"]  # 旧运行引用及失败项绝不被重写。
    finally:  # 清理只针对本测试资料而不删除历史评测记录。
        with SessionLocal.begin() as db:  # 按外键顺序删除新增资料并归还其他索引状态。
            for row in db.scalars(select(Document).where(Document.id.in_(prior_index))).all():  # 不清理此前资料自身。
                row.active_index_version, row.index_status, row.index_error = prior_index[row.id]  # 恢复开始前的检索可见性。
            if document_id is not None:  # 创建前发生异常时无需清理。
                db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))  # 删除本轮新分片。
                db.execute(delete(Document).where(Document.id == document_id))  # 删除本轮测试文档。
        settings.document_dir = previous  # 其他测试继续使用原目录。

def test_unavailable_and_blocked_model_are_not_passes(client: TestClient):  # 模型不可用及真实执行超时均不能通过。
    headers = login(client)  # 获取管理员会话。
    batch = upload(client, headers)  # 真实 CSV 数据仍可被查询。
    client.app.state.embedding_provider = FakeEmbeddings()  # 检索不会联网。
    class UnavailableModel:  # 在生成阶段报告服务不可用。
        def stream(self, system: str, user: str):  # 故障发生在迭代开始时。
            raise RuntimeError("不可用")  # 工作流应转换为受控错误。
            yield ""  # 保持生成器接口。
    client.app.state.chat_model = UnavailableModel()  # 不发送替代业务答案。
    failed = detail(client, trigger(client, headers, batch)["id"])  # 读取失败记录。
    assert failed["status"] == "failed" and all(item["status"] == "failed" and item["error"] for item in failed["items"])  # 故障绝不通过。
    class SlowModel:  # 模拟无法在运行时限内结束的外部模型。
        def stream(self, system: str, user: str):  # 迭代时才开始等待。
            sleep(0.1)  # 比下方 0.02 秒限时更长。
            yield "系统建议补货 24 件。无充分资料依据。"  # 迟到答案不能更新已失败记录。
    client.app.state.chat_model = SlowModel()  # 同一真实图但模型被故意阻塞。
    settings = get_settings()  # 只在本轮测试缩短时限。
    previous = settings.evaluation_timeout_seconds  # 记录默认期限。
    try:  # 防止本轮设置影响其他测试。
        settings.evaluation_timeout_seconds = 0.02  # 不让测试等待真实模型超时。
        timed = detail(client, trigger(client, headers, batch)["id"])  # 后台任务在期限内停止等待。
        assert timed["status"] == "failed" and timed["error"] == "评测运行超时"  # 整轮结果明确失败。
        assert all(item["status"] == "timeout" for item in timed["items"])  # 尚未完成的每例均标超时。
        assert timed["items"][0]["ai_request_id"] and client.get(f"/api/engineering/ai-runs/{timed['items'][0]['ai_request_id']}").json()["data"]["status"] == "failed"  # 已启动的超时请求仍可追踪诊断。
        sleep(0.12)  # 确保迟到模型线程结束。
        assert detail(client, timed["id"])["items"] == timed["items"]  # 迟到结果不得回填为成功。
    finally:  # 还原运行期限。
        settings.evaluation_timeout_seconds = previous  # 下一用例使用正式配置。
