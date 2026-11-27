"""通过真实 HTTP 接口验收批次 SKU 对话持久化与工程诊断。"""  # 模型与向量均使用可控替身而非外部服务。
import io  # 为同批次双 SKU 构造真实 CSV 上传流。
import json  # 解析流式响应中的事件负载。
from datetime import date, timedelta  # 创建导入校验允许的销售日期。
from pathlib import Path  # 将资料原文放进本次测试临时目录。
from fastapi.testclient import TestClient  # 模拟重新启动或重新登录后的新客户端。
from sqlalchemy import delete, select  # 精确清理测试新索引并保存原有资料状态。
from app.db import SessionLocal  # 清理时使用隔离测试库会话。
from app.models import Document, DocumentChunk  # 不影响其他测试用例建立的资料。
from app.chat_model import ChatFailure  # 模拟模型拒绝和中途断流。
from app.config import get_settings  # 临时替换资料目录并在结束时恢复。
from test_search import FakeEmbeddings, add_document, rebuild  # 重用确定性的真实索引重建辅助函数。
from test_sku_decisions import AS_OF, login, upload  # 真实接口登录和导入，不绕过业务校验。


class ControlledChat:  # 只替代外部模型，保留真实 HTTP、数据库及检索链路。
    def __init__(self, answer: str = "确认与调整用于有参考量时的复核。无充分资料依据。") -> None:  # 默认提供规则解释且不伪造引用。
        self.answer = answer  # 每次调用可切换可控输出。
        self.mode = "ok"  # 可分别模拟生成失败和部分输出后的断流。
        self.calls: list[tuple[str, str]] = []  # 观察模型实际收到的历史上下文和当轮事实。

    def stream(self, system: str, user: str):  # 保持与真实聊天适配器相同的公开调用接口。
        self.calls.append((system, user))  # 记录事实而不模拟业务工具的结果。
        if self.mode == "refuse":  # 第一段之前发生模型故障。
            raise ChatFailure("模型拒绝回答")  # 失败不能留下一条完成的回答。
        yield self.answer  # 输出由测试指定，服务仍负责核验并分句。
        if self.mode == "interrupt":  # 已输出部分文本后模拟上游断流。
            raise ChatFailure("模型流提前中断")  # 不得发出完成事件。


def stream_events(response) -> list[tuple[str, dict]]:  # 解析实际 SSE 而非直接调用工作流函数。
    return [(part.split("\n")[0][7:], json.loads(part.split("\n")[1][6:])) for part in response.text.strip().split("\n\n")]  # 所有事件负载必须是 JSON。


def ask(client: TestClient, headers: dict, batch: int, sku: str, question: str):  # 每轮使用独立的受保护流请求。
    response = client.post(f"/api/batches/{batch}/skus/{sku}/chat/stream", headers=headers, json={"question": question})  # 通过 POST 引发持久化。
    assert response.status_code == 200, response.text  # 允许流内报告模型错误，但目标必须有效。
    return response, stream_events(response)  # 同时保留请求 ID 和完成状态。


def history(client: TestClient, batch: int, sku: str, *, page: int = 1, page_size: int = 20):  # 仅通过公开历史接口读取消息。
    response = client.get(f"/api/batches/{batch}/skus/{sku}/conversations", params={"page": page, "page_size": page_size})  # 分页固定目标批次和 SKU。
    assert response.status_code == 200, response.text  # 无对话的合法目标也应返回空页。
    return response.json()  # 保留分页元信息以核对总数。


def upload_two_skus(client: TestClient, headers: dict) -> int:  # 创建同一批次内两个合法 SKU 测试隔离。
    days = [(date.fromisoformat(AS_OF) - timedelta(days=offset)).isoformat() for offset in range(14)]  # 避免缺销售日影响模型核验。
    files = {  # 四份真实 CSV 含相同规则但两个不同业务键。
        "skus.csv": "sku_code,style_code,style_name,color,size,supplier_code,sale_status,start_sale_date\nS,ST,衬衫,蓝,M,P,normal,2026-11-06\nT,ST,衬衫,红,L,P,normal,2026-11-06\n",  # T 与 S 属于同一批次。
        "daily_sales.csv": "sku_code,sale_date,sold_units,stockout\n" + "".join(f"{sku},{day},2,false\n" for sku in ("S", "T") for day in days),  # 两个 SKU 各有十四个有效日。
        "inventory.csv": "sku_code,available_units\nS,2\nT,2\n",  # v5 下两者的备货目标缺口均为二十四件。
        "suppliers.csv": "supplier_code,supplier_name,lead_time_days\nP,工厂,6\n",  # 供应商与 SKU 属于同一导入批次。
    }  # 使用四文件导入格式。
    uploads = {name: (name, io.BytesIO(content.encode("utf-8")), "text/csv") for name, content in files.items()}  # 每份文件拥有独立流。
    response = client.post("/api/import-batches", headers=headers, data={"name": "双 SKU 对话", "as_of_date": AS_OF}, files=uploads)  # v5 只提交批次名称和基准日。
    assert response.status_code == 200, response.text  # 不把数据导入错误误判为对话失败。
    return response.json()["data"]["batch_id"]  # 后续均固定这个批次编号。


def test_t16_isolation_pagination_relogin_and_restart(client: TestClient):  # 跨批次及同批次不同 SKU 的历史完全隔离。
    headers = login(client)  # 持久化必须经过认证写请求。
    client.app.state.embedding_provider = FakeEmbeddings()  # 空资料时也不请求真实向量服务。
    model = ControlledChat()  # 回答只由可控模型提供。
    client.app.state.chat_model = model  # 应用真实流接口调用替身。
    older = upload_two_skus(client, headers)  # 初始批次有 S 和 T。
    newer = upload(client, headers, inventory=20, name="同名新批次")  # T16：新批次 S 需要补足备货目标，但旧对话不变。
    for question, batch, sku in (("旧批次第一次追问", older, "S"), ("旧批次第二次追问", older, "S"), ("同批次另一 SKU", older, "T")):  # 用真实请求分别产生历史。
        response, events = ask(client, headers, batch, sku, question)  # 请求 ID 不能与其他轮共用。
        assert events[-1][0] == "done" and events[-1][1]["request_id"] == response.headers["x-request-id"]  # 每轮必须完整成功。
    assert history(client, newer, "S")["meta"]["total"] == 0  # 新批次同名 SKU 不继承旧对话。
    assert history(client, older, "T")["meta"]["total"] == 1  # 同批次 T 不继承 S 的两轮记录。
    first = history(client, older, "S", page=1, page_size=1)  # 一页只读取一条。
    second = history(client, older, "S", page=2, page_size=1)  # 下一页必须是另一条而非重复。
    assert first["meta"]["total"] == second["meta"]["total"] == 2  # 页大小不影响总数。
    assert {item["question"] for item in first["data"]["items"] + second["data"]["items"]} == {"旧批次第一次追问", "旧批次第二次追问"}  # 两次提问均可完整回看。
    assert all(item["answer"] == model.answer and item["status"] == "completed" and item["created_at"] for item in first["data"]["items"] + second["data"]["items"])  # 完整回答、完成状态与时间持久保存。
    assert history(client, older, "S", page=3, page_size=1)["data"]["items"] == []  # 越界页为空且不回退上一页。
    for params in ({"page": 0}, {"page_size": 101}):  # 分页边界与其他只读接口保持一致。
        assert client.get(f"/api/batches/{older}/skus/S/conversations", params=params).status_code == 422  # 非法页码和过大页大小均被拒绝。
    assert client.get(f"/api/batches/{older}/skus/UNKNOWN/conversations").status_code == 404  # 不存在的同批次 SKU 不回退至其他会话。
    assert client.get("/api/batches/99999999/skus/S/conversations").status_code == 404  # 不存在的批次不可展示历史。
    assert client.post("/api/auth/logout", headers=headers).status_code == 200  # 登出撤销原浏览器会话。
    assert client.get(f"/api/batches/{older}/skus/S/conversations").status_code == 401  # 登出后不能读取历史。
    with TestClient(client.app, base_url="http://localhost:8000") as resumed:  # 新客户端模拟重新打开应用而不是保留旧 cookie。
        login(resumed)  # 重新登录从持久存储读取旧记录。
        assert history(resumed, older, "S")["meta"]["total"] == 2  # 数据不随原会话结束而消失。
    from app.main import create_app  # 实际创建新应用对象模拟进程内重启。
    with TestClient(create_app(), base_url="http://localhost:8000") as restarted:  # 不复制旧应用内存状态。
        login(restarted)  # 新应用必须靠数据库恢复对话。
        assert {item["question"] for item in history(restarted, older, "S")["data"]["items"]} == {"旧批次第一次追问", "旧批次第二次追问"}  # 历史不能仅放在应用内存。


def test_failed_interrupted_retry_and_fresh_details(client: TestClient):  # 失败恢复不把部分片段当成成功，并重新取得当前事实。
    headers = login(client)  # 获取当前写接口防伪头。
    batch = upload(client, headers)  # 默认系统建议二十四件。
    client.app.state.embedding_provider = FakeEmbeddings()  # 避免联网检索。
    model = ControlledChat("确认与调整用于有参考量时的复核。无充分资料依据。")  # 可控制故障的模型文本。
    client.app.state.chat_model = model  # 所有轮次共用替身以观察上下文变化。
    model.mode = "refuse"  # 先模拟模型尚未输出便拒绝。
    _, failed = ask(client, headers, batch, "S", "最初的问题")  # 此次只应留失败状态。
    assert failed[-1][0] == "error" and not any(name == "done" for name, _ in failed)  # 拒绝不能伪装成功。
    model.mode = "interrupt"  # 再模拟部分输出后网络断流。
    _, interrupted = ask(client, headers, batch, "S", "部分回答的问题")  # 不能丢弃失败轨迹。
    assert any(name == "delta" for name, _ in interrupted) and interrupted[-1][0] == "error"  # 先发送过片段再进入故障。
    model.mode = "ok"  # 恢复模型正常输出。
    _, retried = ask(client, headers, batch, "S", "部分回答的问题")  # 重试追加独立完整记录。
    assert retried[-1][0] == "done"  # 仅重试成功的一轮可标完成。
    records = history(client, batch, "S")["data"]["items"]  # 从公开接口检查运营历史。
    assert len(records) == 1 and records[0]["status"] == "completed"  # 失败/中断不进入运营历史。
    assert records[0]["answer"] == model.answer and records[0]["question"] == "部分回答的问题"  # 最新重试保留真正完整文本。
    assert "recommendation_units" not in model.calls[-1][1] and "decision" not in model.calls[-1][1]  # 规则解释不喂入 SKU 决策。
    review = client.post(f"/api/batches/{batch}/skus/S/reviews", headers={**headers, "Idempotency-Key": "persistent-chat-refresh"}, json={"action": "adjust", "final_units": 7, "reason": "后续人工核查"})  # 两轮之间改变同批次 SKU 的当前复核事实。
    assert review.status_code == 200, review.text  # 复核追加已被业务接口提交。
    _, followup = ask(client, headers, batch, "S", "现在的人工复核结果是什么")  # 继续追问时读取会话历史。
    assert followup[-1][0] == "done"  # 追问仍应成功完成。
    assert "recommendation_units" not in model.calls[-1][1]  # 人工复核后也不把建议量塞进模型。


def test_new_index_keeps_old_answer_and_reference_snapshot(client: TestClient, tmp_path: Path):  # 重建后新引用变化但旧记录保持原样。
    settings = get_settings()  # 获取共享服务配置。
    previous = settings.document_dir  # 结束时归还原始资料目录。
    settings.document_dir = tmp_path / "knowledge"  # 原文编辑仅写当前用例目录。
    client.app.state.embedding_provider = FakeEmbeddings()  # 向量重建及问答检索均可控。
    model = ControlledChat("交期变动须人工复核。")  # 只使用资料中的非数值文字。
    client.app.state.chat_model = model  # 不连接生产对话模型。
    document_id = None  # 只清理由当前测试新增的资料和分片。
    prior_index = {}  # 重建会激活其他测试资料，需还原它们的检索指针。
    with SessionLocal() as db:  # 只读会话记录运行前的资料索引状态。
        prior_index = {row.id: (row.active_index_version, row.index_status, row.index_error) for row in db.scalars(select(Document)).all()}  # 保留每篇旧资料原有版本。
    try:  # 不论断言是否通过都恢复全局设置。
        headers = login(client)  # 资料更新和问答均要求登录。
        batch = upload(client, headers)  # 为索引问答提供真实 SKU 计算事实。
        document = add_document(client, headers, "# 交期规则\n交期变动须人工复核。")  # 建立第一版真实引用。
        document_id = document["id"]  # 清理时只删除本轮创建的记录。
        assert rebuild(client, headers)["status"] == "updated"  # 索引版本一已激活。
        _, first = ask(client, headers, batch, "S", "交期变动如何处理")  # 使用旧索引回答。
        assert first[-1][0] == "done"  # 只保存真实成功的首轮。
        old = next(item for item in history(client, batch, "S")["data"]["items"] if item["question"] == "交期变动如何处理")  # 固化接口返回的旧快照。
        assert any(ref["document_id"] == document["id"] and ref["content"] == "交期变动须人工复核。" for ref in old["references"])  # 引用来自第一版实际片段。
        updated = client.put(f"/api/documents/{document['id']}", headers=headers, json={"content": "# 交期规则\n交期变动改为先核对供应商。"})  # 编辑原文不应修改旧对话。
        assert updated.status_code == 200 and rebuild(client, headers)["status"] == "updated"  # 第二版索引已经激活。
        model.answer = "交期变动改为先核对供应商。"  # 新模型文本匹配已激活新版资料。
        _, later = ask(client, headers, batch, "S", "现在交期变动如何处理")  # 同一批次 SKU 的新追问。
        assert later[-1][0] == "done"  # 新版完成后才可回看。
        records = history(client, batch, "S")["data"]["items"]  # 仅通过历史接口比较两轮。
        assert next(item for item in records if item["question"] == "交期变动如何处理") == old  # 旧回答、引用、规则/索引/提示词版本与时间全部不变。
        latest = next(item for item in records if item["question"] == "现在交期变动如何处理")  # 找到新版问答。
        assert latest["answer"] == model.answer and latest["status"] == "completed"  # 不从旧索引复制回答。
        old_reference = next(ref for ref in old["references"] if ref["document_id"] == document["id"])  # 仅对本轮资料版本做精确比较。
        assert any(ref["document_id"] == document["id"] and ref["content"] == "交期变动改为先核对供应商。" and ref["index_version"] != old_reference["index_version"] for ref in latest["references"])  # 新引用明确指向新版。
        assert "recommendation_units" not in model.calls[-1][1]  # 连续追问仍不喂入 SKU 决策数值。
    finally:  # 其他测试不应复用本次临时目录。
        with SessionLocal.begin() as db:  # 把重建前已有资料的索引指针逐一恢复。
            for row in db.scalars(select(Document).where(Document.id.in_(prior_index))).all():  # 不触碰别的测试资料。
                row.active_index_version, row.index_status, row.index_error = prior_index[row.id]  # 恢复旧资料原先的检索可见性。
            if document_id is not None:  # 首次创建失败时无资料需要移除。
                db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))  # 先删除有外键的历史分片。
                db.execute(delete(Document).where(Document.id == document_id))  # 再移除本测试创建的资料。
        settings.document_dir = previous  # 恢复资料目录设置。


def test_admin_diagnostics_pagination_by_id_and_redaction(client: TestClient):  # 工程诊断必须能关联模型和真实工具调用。
    headers = login(client)  # 当前初始账号具备管理员身份。
    batch = upload(client, headers)  # 提供合法路径目标。
    client.app.state.embedding_provider = FakeEmbeddings()  # 不触发实际向量 API。
    model = ControlledChat()  # 模型替身不持有真实密钥。
    client.app.state.chat_model = model  # 通过正常流接口产生诊断。
    successful, complete = ask(client, headers, batch, "S", "本轮建议是什么")  # 第一次应成功。
    assert complete[-1][0] == "done"  # 只查看真实完成的调用。
    model.mode = "refuse"  # 第二次产生可追踪故障。
    unsuccessful, error = ask(client, headers, batch, "S", "故障发生在哪里")  # 故障同样需要记录。
    assert error[-1][0] == "error"  # 不假造故障回答。
    identifiers = {successful.headers["x-request-id"], unsuccessful.headers["x-request-id"]}  # 使用服务生成的请求 ID 精确回查。
    listed = client.get("/api/engineering/ai-runs", params={"page": 1, "page_size": 1})  # 管理员读取第一页。
    next_page = client.get("/api/engineering/ai-runs", params={"page": 2, "page_size": 1})  # 翻页验证稳定总数。
    assert listed.status_code == next_page.status_code == 200  # 工程路由只读且允许管理员。
    assert listed.json()["meta"]["total"] == next_page.json()["meta"]["total"] and listed.json()["meta"]["total"] >= 2  # 两次调用均可诊断。
    for request_id in identifiers:  # 不依赖全库中其他测试生成的调用顺序。
        response = client.get(f"/api/engineering/ai-runs/{request_id}")  # 按本轮请求 ID 读取详情。
        assert response.status_code == 200, response.text  # 诊断记录必须持久可查。
        detail = response.json()["data"]  # 只通过受保护 HTTP 检查可观察结果。
        assert detail["request_id"] == request_id and detail["model"]  # 保留请求 ID 与实际模型标识。
        assert detail["tool_trace"] and detail["latency_ms"] >= 0  # 保留已运行工具轨迹和耗时。
        assert "token_usage" in detail and "error" in detail  # 模型不返回用量时仍应明确为空值而非丢字段。
        assert "API_KEY" not in response.text and "Bearer " not in response.text  # 诊断不得泄漏任何授权信息。
    assert client.get("/api/engineering/ai-runs/nonexistent-request-id").status_code == 404  # 不存在的 ID 不回退到其他记录。


def test_anonymous_cannot_read_history_or_diagnostics(client: TestClient):  # 全部持久记录都必须先认证。
    headers = login(client)  # 建立一份真实的目标数据。
    batch = upload(client, headers)  # 目标确实存在以防假阳性。
    with TestClient(client.app, base_url="http://localhost:8000") as anonymous:  # 新 cookie 容器不继承登录态。
        assert anonymous.get(f"/api/batches/{batch}/skus/S/conversations").status_code == 401  # 匿名看不到问答历史。
        assert anonymous.get("/api/engineering/ai-runs").status_code == 401  # 匿名看不到诊断列表。
        assert anonymous.get("/api/engineering/ai-runs/nonexistent-request-id").status_code == 401  # 身份检查早于诊断记录查找。
        assert anonymous.post(f"/api/batches/{batch}/skus/S/chat/stream", headers={"Origin": "http://localhost:8000"}, json={"question": "查看历史"}).status_code == 401  # 匿名不能创建持久记录。
