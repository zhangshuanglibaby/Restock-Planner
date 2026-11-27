import csv  # 解析下载的真实 CSV 检查转义结果。
import io  # 给 CSV 读取器提供文本缓冲区。
import pytest  # 对非法动作进行参数化测试。
from fastapi.testclient import TestClient  # 通过外部 HTTP 接口验证复核流程。
from sqlalchemy import func, select  # 验证保存前后库存记录完全不变。
from sqlalchemy.orm import Session  # 读取隔离测试库中已有批次数据。
from app.db import engine  # 测试夹具提供独立的数据库 schema。
from app.models import Inventory, Review  # 仅用于验证数据副作用与记录数。
from app.reviews import safe_cell  # 检查导出时各类公式前缀的文本保护。
from test_sku_decisions import login, upload  # 使用现有的真实登录和四文件导入辅助函数。


def post_review(client: TestClient, headers: dict, batch: int, key: str, body: dict, sku: str = "S"):  # 每次提交都显式提供幂等键。
    return client.post(f"/api/batches/{batch}/skus/{sku}/reviews", headers={**headers, "Idempotency-Key": key}, json=body)  # 保持同源和 CSRF 请求头。


def test_confirm_adjust_history_and_idempotency(client: TestClient):  # 验证原样确认、主动修改、重复提交和最新状态。
    headers = login(client)  # 获取有效会话和 CSRF。
    batch = upload(client, headers)  # 真实导入有 24 件建议的 SKU。
    base = f"/api/batches/{batch}/skus/S"  # 后续请求固定当前批次及 SKU。
    confirm = post_review(client, headers, batch, "confirm-first", {"action": "confirm"})  # 确认时省略最终量，由服务端取建议。
    assert confirm.status_code == 200 and confirm.json()["data"]["original_units"] == 24  # 服务器保存真实系统建议。
    assert confirm.json()["data"]["final_units"] == 24  # 原样确认的最终量应与建议一致。
    assert confirm.json()["data"]["rule_snapshot"]["rule_version"] == "5"  # 复核快照固定为 v5 备货目标规则。
    duplicate = post_review(client, headers, batch, "confirm-first", {"action": "confirm"})  # 意外双击复用同一键。
    assert duplicate.status_code == 200 and duplicate.json()["data"] == confirm.json()["data"]  # 不再创建第二条记录。
    adjusted = post_review(client, headers, batch, "adjust-next", {"action": "adjust", "final_units": 0, "reason": "核对销量后改为零件"})  # 新键表示主动再次复核。
    assert adjusted.status_code == 200 and adjusted.json()["data"]["final_units"] == 0  # 零是合法修改量。
    assert adjusted.json()["data"]["rule_snapshot"]["recommendation_units"] == 24  # 保留提交时的规则建议快照。
    records = client.get("/api/reviews", params={"batch_id": batch, "sku_code": "S", "page_size": 1}).json()  # 按批次与 SKU 分页查看。
    assert records["meta"]["total"] == 2 and records["data"]["items"][0]["id"] == adjusted.json()["data"]["id"]  # 历史追加、最新排前。
    assert client.get("/api/reviews", params={"batch_id": batch, "page": 2, "page_size": 1}).json()["data"]["items"][0]["id"] == confirm.json()["data"]["id"]  # 旧记录不被覆盖。
    detail = client.get(base).json()["data"]  # 详情重新读取计算值与复核历史。
    assert detail["recommendation_units"] == 24 and detail["review_status"] == "已调整"  # 人工修改不改变系统风险和建议。
    assert detail["latest_review"]["id"] == adjusted.json()["data"]["id"] and len(detail["review_history"]) == 2  # 详情历史与列表一致。
    listed = client.get(f"/api/batches/{batch}/skus", params={"review": "已调整"}).json()  # 列表可筛选最新状态。
    assert listed["meta"]["total"] == 1 and listed["data"]["items"][0] == detail  # 列表与详情共用状态口径。
    assert client.get(f"/api/batches/{batch}/skus", params={"review": "待处理"}).json()["meta"]["total"] == 0  # 旧状态不再作为最新状态。
    conflict = post_review(client, headers, batch, "confirm-first", {"action": "adjust", "final_units": 1, "reason": "改量"})  # 不同请求不能错误复用旧结果。
    assert conflict.status_code == 409 and client.get("/api/reviews", params={"batch_id": batch}).json()["meta"]["total"] == 2  # 冲突不会追加记录。


def test_reject_invalid_actions_forged_units_and_missing_recommendation(client: TestClient):  # 覆盖非法输入和无建议场景。
    headers = login(client)  # 登录后导入两种业务状态。
    suggested = upload(client, headers)  # 当前 SKU 有 24 件建议。
    invalid = (  # 每项均不应写入复核历史。
        {"action": "confirm", "final_units": 9},  # 确认不能暗中修改量。
        {"action": "adjust", "final_units": 24, "reason": "未改量"},  # 相同数量不是调整。
        {"action": "adjust", "final_units": -1, "reason": "负数"},  # 不接受负整数。
        {"action": "adjust", "final_units": 1.5, "reason": "小数"},  # 不接受小数。
        {"action": "adjust", "final_units": True, "reason": "布尔"},  # 布尔值不是整数件数。
        {"action": "adjust", "final_units": 2147483648, "reason": "溢出"},  # 不超过数据库整数上限。
        {"action": "confirm", "original_units": 99},  # 系统建议不能由客户端伪造。
        {"action": "needs_data", "reason": "错误动作"},  # 有建议时不应作为无数据备注。
    )  # 合并检查所有非授权业务输入。
    for index, body in enumerate(invalid):  # 逐个用独立键试探输入验证。
        assert post_review(client, headers, suggested, f"bad-{index}", body).status_code == 422  # 非法请求一律拒绝。
    no_suggestion = upload(client, headers, valid_days=6, start_sale_date=None)  # 未知开售日且仅六天记录，系统建议为空。
    for index, body in enumerate(({"action": "confirm"}, {"action": "adjust", "final_units": 1, "reason": "猜测"}, {"action": "needs_data"}, {"action": "needs_data", "final_units": 0, "reason": "核查"})):  # 无建议不得确认或伪造最终量。
        assert post_review(client, headers, no_suggestion, f"missing-{index}", body).status_code == 422  # 只允许真正的核查备注。
    saved = post_review(client, headers, no_suggestion, "missing-note", {"action": "needs_data", "reason": "待核对缺失销售日"})  # 保存合法核查备注。
    assert saved.status_code == 200 and saved.json()["data"]["original_units"] is None and saved.json()["data"]["final_units"] is None  # 原建议和最终量保持空值。
    assert saved.json()["data"]["rule_snapshot"]["rule_version"] == "5"  # 无建议场景同样写入 v5 快照。
    assert client.get(f"/api/batches/{no_suggestion}/skus/S").json()["data"]["review_status"] == "待补数据"  # 状态由最新记录决定。
    note_export = client.get("/api/reviews/export", params={"batch_id": no_suggestion})  # 核查备注也属于复核结果。
    note_rows = list(csv.DictReader(io.StringIO(note_export.content.decode("utf-8-sig"))))  # 读取导出记录确认空量语义。
    assert len(note_rows) == 1 and note_rows[0]["原建议量"] == note_rows[0]["最终量"] == ""  # 不把无建议误写为零件。
    assert note_rows[0]["原因/备注"] == "待核对缺失销售日"  # 核查备注保持原意。
    assert client.get("/api/reviews", params={"batch_id": suggested}).json()["meta"]["total"] == 0  # 非法请求没有留下记录。


def test_v5_zero_recommendation_confirmable_with_optional_notes(client: TestClient):  # Q=0 可确认；备注选填；任意基准日无计划日门槛。
    headers = login(client)  # 取得可写会话。
    batch = upload(client, headers, inventory=30)  # A=2、L=6、T=7、I=30 → Q=max(0,ceil(26-30))=0。
    detail = client.get(f"/api/batches/{batch}/skus/S").json()["data"]  # 读取备货目标规则结果。
    assert detail["rule_version"] == "5" and detail["recommendation_units"] == 0  # 零件是确定参考量。
    assert not {"is_order_day", "next_order_date", "plan_start_date", "order_cycle_days"} & detail.keys()  # 不再暴露排期字段。
    confirmed = post_review(client, headers, batch, "zero-confirm", {"action": "confirm", "final_units": 0, "reason": "  "})  # 预填零件且空白备注可选。
    assert confirmed.status_code == 200, confirmed.text  # Q=0 允许确认。
    first = confirmed.json()["data"]  # 核对服务端落库结果。
    assert first["action"] == "confirm" and first["original_units"] == first["final_units"] == 0  # 零件确认合法。
    assert first["reason"] is None  # 空白备注不落库。
    assert first["rule_snapshot"] == {"rule_version": "5", "as_of_date": "2026-11-19", "lead_time_days": 6, "stock_days": 7, "target_days": 13, "target_end_date": "2026-11-25", "valid_days": 14, "total_sold_units": 28, "inventory_units": 30, "recommendation_units": 0}  # v5 快照固定备货参数且不含排期字段。
    adjusted = post_review(client, headers, batch, "zero-adjust", {"action": "adjust", "final_units": 1})  # 调整可不填原因。
    assert adjusted.status_code == 200 and adjusted.json()["data"]["final_units"] == 1 and adjusted.json()["data"]["reason"] is None  # 备注选填。
    noted = post_review(client, headers, batch, "zero-adjust-note", {"action": "adjust", "final_units": 2, "reason": "  人工加量  "})  # 有备注时保留内容。
    assert noted.status_code == 200 and noted.json()["data"]["reason"] == "人工加量"  # 只清理首尾空白。
    assert client.get(f"/api/batches/{batch}/skus/S").json()["data"]["review_status"] == "已调整"  # 最新动作决定状态。


@pytest.mark.parametrize("case,options", (("zero-sales", {"sold": 0}), ("missing-inventory", {"inventory": None}), ("season-end", {"status": "season_end"}), ("all-stockout", {"stockouts": 14, "valid_days": 0})))  # Q=null 的四类数据原因。
def test_v5_null_recommendation_only_allows_needs_data(client: TestClient, case: str, options: dict):  # 无确定建议只能保存核查备注。
    headers = login(client)  # 登录后构造异常批次。
    batch = upload(client, headers, **options)  # 每组只改变一项证据。
    detail = client.get(f"/api/batches/{batch}/skus/S").json()["data"]  # 确认建议为空。
    assert detail["rule_version"] == "5" and detail["recommendation_units"] is None  # null 与零件严格区分。
    for index, body in enumerate(({"action": "confirm"}, {"action": "adjust", "final_units": 1}, {"action": "needs_data"}, {"action": "needs_data", "reason": "  "}, {"action": "needs_data", "final_units": 0, "reason": "请核查"})):  # 无建议不允许确认、修改或空备注。
        assert post_review(client, headers, batch, f"{case}-null-invalid-{index}", body).status_code == 422  # 拒绝错误状态。
    saved = post_review(client, headers, batch, f"{case}-null-needs-data", {"action": "needs_data", "reason": "  请核对原始数据  "})  # 必填核查说明。
    assert saved.status_code == 200, saved.text  # 仅 needs_data 可保存。
    record = saved.json()["data"]  # 核对空值语义。
    assert record["action"] == "needs_data" and record["reason"] == "请核对原始数据"  # 备注必填并清理空白。
    assert record["original_units"] is None and record["final_units"] is None  # 不伪造零件。
    assert record["rule_snapshot"]["rule_version"] == "5" and record["rule_snapshot"]["recommendation_units"] is None  # 快照保留空建议。
    assert client.get(f"/api/batches/{batch}/skus/S").json()["data"]["review_status"] == "待补数据"  # 状态来自最新记录。


@pytest.mark.parametrize("stock_days", [1, 7, 365])
def test_v5_review_saves_selected_stock_days_snapshot(client: TestClient, stock_days: int):
    headers = login(client)
    batch = upload(client, headers, inventory=12)
    response = post_review(client, headers, batch, f"stock-{stock_days}", {"action": "confirm", "stock_days": stock_days})
    assert response.status_code == 200, response.text
    record = response.json()["data"]
    assert record["original_units"] == record["final_units"] == 2 * stock_days
    assert (record["rule_snapshot"]["rule_version"], record["rule_snapshot"]["stock_days"], record["rule_snapshot"]["target_days"], record["rule_snapshot"]["recommendation_units"]) == ("5", stock_days, 6 + stock_days, 2 * stock_days)
    assert client.get(f"/api/batches/{batch}/skus/S").json()["data"]["recommendation_units"] == 14  # 详情默认 T=7，不沿用复核参数。
    history = client.get("/api/reviews", params={"batch_id": batch}).json()["data"]["items"]
    assert history[0]["rule_snapshot"] == record["rule_snapshot"]  # 历史保留提交时参数。


@pytest.mark.parametrize("stock_days", [0, -1, 366, 1.5, True, "7"])
def test_v5_review_rejects_invalid_stock_days(client: TestClient, stock_days):
    headers = login(client)
    batch = upload(client, headers)
    assert post_review(client, headers, batch, "bad-stock", {"action": "confirm", "stock_days": stock_days}).status_code == 422
    assert client.get("/api/reviews", params={"batch_id": batch}).json()["meta"]["total"] == 0


def test_v5_review_60_inventory_40_daily_2_lead_7_stock_is_300(client: TestClient):
    headers = login(client)
    batch = upload(client, headers, inventory=60, sold=40, lead=2)
    detail = client.get(f"/api/batches/{batch}/skus/S", params={"stock_days": 7}).json()["data"]
    assert (detail["inventory_units"], detail["average_daily_units_raw"], detail["lead_time_days"], detail["stock_days"]) == (60, "40", 2, 7)
    assert detail["target_units_raw"] == "360" and detail["recommendation_units"] == 300  # 40*(2+7)-60。
    review = post_review(client, headers, batch, "example-300", {"action": "confirm", "stock_days": 7})
    assert review.status_code == 200, review.text
    assert review.json()["data"]["original_units"] == review.json()["data"]["final_units"] == 300
    assert review.json()["data"]["rule_snapshot"]["stock_days"] == 7


def test_export_filters_formula_safety_and_no_inventory_effect(client: TestClient):  # 验证跨批次隔离、时间筛选、CSV 防公式和无业务副作用。
    headers = login(client)  # 取得有效认证会话。
    first = upload(client, headers)  # 同名 SKU 的旧批次。
    second = upload(client, headers, inventory=30)  # 新批次建议零件。
    with Session(engine) as db:  # 保存复核前数据库原始数据。
        before = (db.scalar(select(func.count()).select_from(Inventory)), db.scalar(select(Inventory.available_units).where(Inventory.batch_id == first, Inventory.sku_code == "S")))
    old = post_review(client, headers, first, "old", {"action": "adjust", "final_units": 1, "reason": "  =SUM(1,2)"})  # 用户可控原因尝试以空格加公式开头。
    assert old.status_code == 200 and old.json()["data"]["original_units"] == 24  # 旧批次按现货缺口计算。
    new = post_review(client, headers, second, "new", {"action": "confirm", "final_units": 0})  # 同 SKU 新批次建议零件。
    assert new.status_code == 200 and new.json()["data"]["original_units"] == 0  # 不应沿用旧建议。
    exported = client.get("/api/reviews/export", params={"batch_id": first, "sku_code": "S", "action": "adjust"})  # 只导出旧批次的调整结果。
    assert exported.status_code == 200 and "attachment" in exported.headers["content-disposition"]  # 浏览器可以下载文件。
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))  # 按正式 CSV 格式读取中文表头。
    assert len(rows) == 1 and rows[0]["批次ID"] == str(first) and rows[0]["SKU"] == "S"  # 不混入同名 SKU 的新批次。
    assert rows[0]["原建议量"] == "24" and rows[0]["最终量"] == "1" and rows[0]["原因/备注"].startswith("'=")  # 原始建议不受其他批次影响。
    assert rows[0]["复核时间"] and rows[0]["操作者ID"]  # 时间与操作者均存在。
    assert client.get("/api/reviews", params={"batch_id": first, "sku_code": "S"}).json()["meta"]["total"] == 1  # 列表筛选与下载一致。
    assert client.get("/api/reviews", params={"batch_id": second, "sku_code": "S"}).json()["data"]["items"][0]["original_units"] == 0  # 新批次独立保存建议。
    assert client.get("/api/reviews", params={"start_at": "2030-01-01T00:00:00+00:00"}).json()["meta"]["total"] == 0  # 时间起点排除旧结果。
    assert client.get("/api/reviews", params={"end_at": "2030-01-01T00:00:00+00:00", "batch_id": first}).json()["meta"]["total"] == 1  # 时间终点和批次可组合筛选。
    assert client.get("/api/reviews", params={"action": "unknown"}).status_code == 422  # 动作筛选只允许白名单。
    assert client.get("/api/reviews/export", params={"start_at": "2030-01-02T00:00:00+00:00", "end_at": "2030-01-01T00:00:00+00:00"}).status_code == 422  # 下载拒绝倒置时间范围。
    assert len(list(csv.DictReader(io.StringIO(client.get("/api/reviews/export", params={"start_at": "2030-01-01T00:00:00+00:00"}).content.decode("utf-8-sig"))))) == 0  # 时间筛选对导出同样生效。
    with Session(engine) as db:  # 再次核对导出与复核没有触及原始业务表。
        after = (db.scalar(select(func.count()).select_from(Inventory)), db.scalar(select(Inventory.available_units).where(Inventory.batch_id == first, Inventory.sku_code == "S")))
        assert before == after and db.scalar(select(func.count()).select_from(Review).where(Review.batch_id.in_((first, second)))) == 2  # 只有复核表新增记录。


def test_export_formula_prefix_variants():  # 验证用户文本前导符号和空白绕过均受到保护。
    for value in ("=1+1", "+SUM(1)", "-2+3", "@SUM(1)", " \t=1+1"):  # 表格软件可能将这些内容解释为公式。
        assert safe_cell(value) == "'" + value  # 单引号前缀确保其成为文本。
    assert safe_cell("普通说明") == "普通说明" and safe_cell(0) == 0  # 普通文本与数值保持原样。


def test_auth_csrf_and_missing_target(client: TestClient):  # 提交与导出都必须遵守认证和 CSRF。
    headers = login(client)  # 创建受保护的测试批次。
    batch = upload(client, headers)  # 导入一个正常 SKU。
    with TestClient(client.app, base_url="http://localhost:8000") as anonymous:  # 无 cookie 的独立客户端。
        assert anonymous.get("/api/reviews").status_code == 401  # 历史不能匿名读取。
        assert anonymous.get("/api/reviews/export").status_code == 401  # 导出不能匿名下载。
        assert post_review(anonymous, headers, batch, "anon", {"action": "confirm"}).status_code == 401  # 提交不能匿名写入。
    assert client.post(f"/api/batches/{batch}/skus/S/reviews", headers={"Origin": "http://localhost:8000", "Idempotency-Key": "no-csrf"}, json={"action": "confirm"}).status_code == 403  # 有登录但无 CSRF 也不能写入。
    assert post_review(client, headers, 99999999, "unknown-batch", {"action": "confirm"}).status_code == 404  # 不存在的批次拒绝。
    assert post_review(client, headers, batch, "unknown-sku", {"action": "confirm"}, sku="UNKNOWN").status_code == 404  # 不存在的 SKU 拒绝。
    assert client.get("/api/reviews", params={"batch_id": batch}).json()["meta"]["total"] == 0  # 各类失败均没有落库。
