import io  # 将四份 CSV 作为真实 multipart 文件发送。
from datetime import date, timedelta  # 生成固定销售窗口。
from types import SimpleNamespace  # 构造计算函数的只读输入。
import pytest  # 参数化覆盖风险边界。
from fastapi.testclient import TestClient  # 通过真实 HTTP 接口验证列表和详情。


ORIGIN = {"Origin": "http://localhost:8000"}  # 测试客户端可信同源。
AS_OF = "2026-11-19"  # 固定库存快照日期。


def login(client: TestClient) -> dict:  # 为测试取得 cookie 和 CSRF。
    response = client.post("/api/auth/login", json={"username": "admin", "password": "123456"}, headers=ORIGIN)  # 使用隔离测试账号。
    assert response.status_code == 200, response.text  # 登录失败时保留响应。
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}  # 写请求绑定当前会话。


def upload(client: TestClient, headers: dict, *, inventory: int | None = 2, valid_days: int = 14, sold: int = 2, stockouts: int = 0, status: str = "normal", name: str = "测试批次", start_sale_date: str | None = "2026-11-06", lead: int = 6) -> int:  # 构造 v5 真实导入批次。
    days = [(date.fromisoformat(AS_OF) - timedelta(days=offset)).isoformat() for offset in range(14)]  # 销售记录落在合法窗口。
    sales_rows = [f"S,{day},{sold},false" for day in days[:valid_days] if start_sale_date is None or day >= start_sale_date]  # 只生成开售后记录。
    sales_rows += [f"S,{day},0,true" for day in days[valid_days:valid_days + stockouts] if start_sale_date is None or day >= start_sale_date]  # 断货日不计入均值。
    inventory_rows = f"S,{inventory}\n" if inventory is not None else ""  # 缺库存与零库存分开。
    sku_header = "sku_code,style_code,style_name,color,size,supplier_code,sale_status"  # 可选七列表头用于保守兼容。
    sku_date = f",{start_sale_date}" if start_sale_date is not None else ""
    if start_sale_date is not None:
        sku_header += ",start_sale_date"
    files = {"skus.csv": f"{sku_header}\nS,ST,衬衫,蓝,M,P,{status}{sku_date}\n", "daily_sales.csv": "sku_code,sale_date,sold_units,stockout\n" + ("\n".join(sales_rows) + "\n" if sales_rows else ""), "inventory.csv": "sku_code,available_units\n" + inventory_rows, "suppliers.csv": f"supplier_code,supplier_name,lead_time_days\nP,工厂,{lead}\n"}  # v5 供应商只含交期。
    streams = {filename: (filename, io.BytesIO(content.encode("utf-8")), "text/csv") for filename, content in files.items()}  # 每次使用独立文件流。
    response = client.post("/api/import-batches", headers=headers, data={"name": name, "as_of_date": AS_OF}, files=streams)  # v5 不提交排期或安全天数。
    assert response.status_code == 200, response.text  # 输入必须先通过导入校验。
    return response.json()["data"]["batch_id"]  # 返回真实批次 ID。


@pytest.mark.parametrize(("inventory", "risk", "recommendation"), [(8, "存在断货风险", 18), (12, "库存偏紧", 14), (13, "库存偏紧", 13), (14, "库存偏紧", 12), (16, "需要补货", 10), (26, "库存充足", 0), (0, "存在断货风险", 26)])  # 交期风险与备货目标分别判定。
def test_v5_lead_time_boundaries_via_api(client: TestClient, inventory: int, risk: str, recommendation: int):  # 列表和详情共用同一规则。
    headers = login(client)  # 导入受保护批次。
    batch = upload(client, headers, inventory=inventory)  # A=2、L=6、T=7。
    listed = client.get(f"/api/batches/{batch}/skus").json()["data"]["items"][0]  # 读取列表。
    detail = client.get(f"/api/batches/{batch}/skus/S").json()["data"]  # 读取详情。
    assert listed == detail  # 两个接口不能产生不同风险。
    assert (detail["rule_version"], detail["stock_days"], detail["target_days"], detail["target_end_date"]) == ("5", 7, 13, "2026-11-25")  # 备货目标期 L+T，交期日仍仅加 L。
    assert (detail["target_units_raw"], detail["risk"], detail["recommendation_units"]) == ("26", risk, recommendation)  # 校验风险与 Q=max(0,ceil(A*(L+T)-I))。
    assert (listed["average_daily_units_raw"], listed["average_daily_units_display_2dp"]) == ("2", "2.00")  # 整数也保留小数末尾零。
    assert not {"is_order_day", "next_order_date", "next_arrival_date", "order_cycle_days", "plan_start_date"} & detail.keys()  # 响应不再暴露采购排期。


@pytest.mark.parametrize("stock_days", [1, 7, 365])
def test_v5_detail_recalculates_stock_days(client: TestClient, stock_days: int):  # 仅详情支持自选备货天数。
    headers = login(client)
    batch = upload(client, headers, inventory=12)
    response = client.get(f"/api/batches/{batch}/skus/S", params={"stock_days": stock_days})
    assert response.status_code == 200, response.text
    detail = response.json()["data"]
    assert (detail["stock_days"], detail["target_days"], detail["target_units_raw"], detail["recommendation_units"]) == (stock_days, 6 + stock_days, str(2 * (6 + stock_days)), 2 * stock_days)  # 数量跟随参数重算。
    assert detail["target_end_date"] == "2026-11-25"  # 到货日不随备货天数移动。
    assert client.get(f"/api/batches/{batch}/skus").json()["data"]["items"][0]["stock_days"] == 7  # 列表维持默认值。


@pytest.mark.parametrize("stock_days", [0, 366, -1, "abc"])
def test_v5_detail_rejects_invalid_stock_days(client: TestClient, stock_days: int | str):
    headers = login(client)
    batch = upload(client, headers)
    assert client.get(f"/api/batches/{batch}/skus/S", params={"stock_days": stock_days}).status_code == 422


@pytest.mark.parametrize(("options", "risk", "warning"), [({"sold": 0}, "均值参考性弱", "ZERO_SALES"), ({"inventory": None}, "需人工核查", "MISSING_INVENTORY"), ({"status": "season_end"}, "需人工核查", "SPECIAL_SALE_STATUS"), ({"stockouts": 14, "valid_days": 0}, "需人工核查", "NO_VALID_SALES_DAYS")])  # 无确定建议的分流。
def test_v5_no_recommendation_reasons(client: TestClient, options: dict, risk: str, warning: str):  # null 与零件严格区分。
    headers = login(client)  # 取得导入权限。
    batch = upload(client, headers, **options)  # 构造目标异常。
    detail = client.get(f"/api/batches/{batch}/skus/S").json()["data"]  # 查询真实决策。
    assert detail["risk"] == risk and detail["recommendation_units"] is None  # 无确定数量保持 null。
    if warning == "ZERO_SALES":
        assert (detail["average_daily_units_raw"], detail["average_daily_units_display_2dp"]) == ("0", "0.00")
    if warning == "NO_VALID_SALES_DAYS":
        assert (detail["average_daily_units_raw"], detail["average_daily_units_display_2dp"]) == (None, None)
    assert warning in {item["code"] for item in detail["warnings"]}  # 原因必须可定位。


def test_v5_fractional_average_uses_raw_precision():  # 展示取整不能反向影响计算。
    from app.sku_decisions import calculate_decision  # 直接验证深层计算接口。
    end = date(2026, 11, 19)  # 固定快照。
    batch = SimpleNamespace(id=42, as_of_date=end, rule_version="5")  # 当前规则无需排期字段。
    sku = SimpleNamespace(sku_code="S", style_code="ST", style_name="衬衫", color="蓝", size="M", supplier_code="P", sale_status="normal", start_sale_date=end - timedelta(days=6))  # 七天已知开售窗口。
    sales = [SimpleNamespace(sale_date=end - timedelta(days=offset), sold_units=3 if offset == 0 else 2, stockout=False) for offset in range(7)]  # U/D=15/7。
    supplier = SimpleNamespace(supplier_name="工厂", lead_time_days=2)  # 只提供交期。
    item, _ = calculate_decision(batch, sku, sales, SimpleNamespace(available_units=5), supplier)  # 目标需求 135/7。
    assert item["average_daily_units_raw"] == "15/7" and item["average_daily_units_display"] == 3  # 同时保留原始值和展示值。
    assert item["average_daily_units_display_2dp"] == "2.14"  # 两位小数只用于展示。
    assert (item["stock_days"], item["target_days"], item["target_units_raw"], item["recommendation_units"]) == (7, 9, "135/7", 15)  # 用原始精度计算缺口。
    assert item["coverage_days_raw"] == "7/3" and item["risk"] == "库存偏紧"  # C 略高于 L 仍落入偏紧档。


def test_v5_fractional_average_33_over_14_keeps_raw_recommendation():
    from app.sku_decisions import calculate_decision
    end = date(2026, 11, 19)
    batch = SimpleNamespace(id=42, as_of_date=end, rule_version="5")
    sku = SimpleNamespace(sku_code="S", style_code="ST", style_name="衬衫", color="蓝", size="M", supplier_code="P", sale_status="normal", start_sale_date=end - timedelta(days=13))
    sales = [SimpleNamespace(sale_date=end - timedelta(days=offset), sold_units=3 if offset < 5 else 2, stockout=False) for offset in range(14)]
    item, _ = calculate_decision(batch, sku, sales, SimpleNamespace(available_units=12), SimpleNamespace(supplier_name="工厂", lead_time_days=6))
    assert (item["average_daily_units_raw"], item["average_daily_units_display_2dp"]) == ("33/14", "2.36")
    assert (item["target_units_raw"], item["recommendation_units"], item["risk"]) == ("429/14", 19, "存在断货风险")  # 不用展示值回算建议或风险。


def test_v5_lead_time_shortage_is_independent_of_stock_target(client: TestClient):  # 交期内缺货不因建议量改变而消失。
    headers = login(client)
    batch = upload(client, headers, inventory=2)
    early = client.get(f"/api/batches/{batch}/skus/S", params={"stock_days": 1}).json()["data"]
    long = client.get(f"/api/batches/{batch}/skus/S", params={"stock_days": 365}).json()["data"]
    assert early["risk"] == long["risk"] == "存在断货风险"
    assert early["risk_evidence"]["first_negative_date"] == long["risk_evidence"]["first_negative_date"] == "2026-11-21"
    assert early["recommendation_units"] == 12 and long["recommendation_units"] == 740  # 备货目标改变 Q，不改变交期内的缺货证据。
    assert "LEAD_TIME_SHORTAGE" in {item["code"] for item in long["warnings"]}


def test_legacy_batch_is_inactive_without_rewriting_data(client: TestClient):
    from app.sku_decisions import calculate_decision
    from app.db import engine
    from app.models import ImportBatch
    from app.mcp_server import execute
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    end = date(2026, 11, 19)
    sku = SimpleNamespace(sku_code="S", style_code="ST", style_name="衬衫", color="蓝", size="M", supplier_code="P", sale_status="normal", start_sale_date=end - timedelta(days=13))
    sales = [SimpleNamespace(sale_date=end - timedelta(days=offset), sold_units=2, stockout=False) for offset in range(14)]
    with pytest.raises(ValueError, match="已停用"):
        calculate_decision(SimpleNamespace(id=41, as_of_date=end, rule_version="4"), sku, sales, SimpleNamespace(available_units=8), SimpleNamespace(supplier_name="工厂", lead_time_days=6))
    headers = login(client)
    batch = upload(client, headers)
    saved = client.post(f"/api/batches/{batch}/skus/S/reviews", headers={**headers, "Idempotency-Key": "before-retirement"}, json={"action": "confirm"})
    assert saved.status_code == 200
    with Session(engine) as db:
        db.get(ImportBatch, batch).rule_version = "4"
        db.commit()
    listed = client.get("/api/import-batches").json()["data"]
    assert listed["current_batch_id"] is None and all(item["id"] != batch for item in listed["items"])
    assert client.put("/api/import-batches/current", headers=headers, json={"batch_id": batch}).status_code == 409
    assert client.get(f"/api/batches/{batch}/skus").status_code == 409
    assert client.get(f"/api/batches/{batch}/skus/S").status_code == 409
    assert client.get(f"/api/batches/{batch}/skus/S/conversations").status_code == 409
    assert client.post(f"/api/batches/{batch}/skus/S/chat/stream", headers=headers, json={"question": "交期怎么算"}).status_code == 409
    assert client.post(f"/api/batches/{batch}/skus/S/reviews", headers={**headers, "Idempotency-Key": "legacy-review"}, json={"action": "confirm", "stock_days": 7}).status_code == 409
    assert client.get("/api/reviews", params={"batch_id": batch}).status_code == 409
    assert all(row["batch_id"] != batch for row in client.get("/api/reviews", params={"sku_code": "S"}).json()["data"]["items"])
    assert client.get("/api/reviews/export", params={"batch_id": batch}).status_code == 409
    assert client.post("/api/engineering/evaluations", headers=headers, json={"batch_id": batch, "sku_code": "S"}).status_code == 409
    token = client.cookies.get("session")
    assert token
    with pytest.raises(ValueError, match="已停用"):
        execute("review_history", {"batch_id": batch, "sku_code": "S"}, token, "retired-review")
    exported = client.get("/api/reviews/export").text
    assert all(not line.startswith(f"{batch},") for line in exported.lstrip("﻿").splitlines()[1:])
    assert client.post(f"/api/batches/{batch}/skus/S/reviews", headers={**headers, "Idempotency-Key": "before-retirement"}, json={"action": "confirm"}).status_code == 409
    with Session(engine) as db:
        from app.models import Review
        assert db.get(ImportBatch, batch).rule_version == "4"  # 停用不修改或清理旧批次。
        assert db.scalar(select(Review).where(Review.idempotency_key == "before-retirement")).id == saved.json()["data"]["id"]


def test_v5_stored_transit_never_changes_decision(client: TestClient):  # 旧在途表中的记录不能参与新规则。
    from app.db import engine  # 读取测试 schema。
    from app.models import InTransit  # 模拟遗留记录。
    from sqlalchemy.orm import Session  # 写入独立测试事务。
    headers = login(client)  # 先导入合法批次。
    batch = upload(client, headers)  # 基准建议四件。
    baseline = client.get(f"/api/batches/{batch}/skus/S").json()["data"]  # 保存基准结论。
    with Session(engine) as db:
        db.add(InTransit(batch_id=batch, transit_id="OLD", sku_code="S", units=1000, expected_arrival_date=date(2026, 11, 24), transit_status="confirmed"))  # 插入遗留在途。
        db.commit()  # 提交后重新查询。
    assert client.get(f"/api/batches/{batch}/skus/S").json()["data"] == baseline  # 决策完全不变。
