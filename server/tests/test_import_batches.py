import io  # 为每次 API 请求重新构造上传文件流。
from datetime import date
import pytest  # 临时捕获人为模拟的数据库故障。
from sqlalchemy import event, func, select  # 查询实际批次行数并注入写入失败以验证事务。
from sqlalchemy.orm import Session  # 使用隔离测试库核对原子性。
from app.db import engine  # 访问测试专用的数据库引擎。
from app.models import CurrentBatch, DailySale, ImportBatch, Inventory, SKU, Supplier  # 检查批次隔离及供应商交期字段。


ORIGIN = {"Origin": "http://localhost:8000"}  # 与测试客户端同源的浏览器请求头。


def sign_in(client) -> dict:  # 通过真实登录接口取得可用的防伪请求头。
    response = client.post("/api/auth/login", headers=ORIGIN, json={"username": "admin", "password": "123456"})  # 使用测试夹具中的演示账户。
    assert response.status_code == 200  # 后续请求必须具有有效 cookie。
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}  # 将 token 绑定到本次会话。


def dataset() -> dict[str, str]:  # 构造覆盖零值与缺行的完整四份文件。
    return {  # 每份文件都具有 PRD 规定的表头。
        "skus.csv": "sku_code,style_code,style_name,color,size,supplier_code,sale_status,start_sale_date\nA,STYLE,示例,黑,M,S,normal,2026-11-07\nB,STYLE,示例,白,L,S,normal,2026-11-20\n",  # SKU B 故意没有销售和库存。
        "daily_sales.csv": "sku_code,sale_date,sold_units,stockout\nA,2026-11-20,0,false\n",  # 显式零销量是有效记录。
        "inventory.csv": "sku_code,available_units\nA,0\n",  # 显式零库存也应存储。
        "suppliers.csv": "supplier_code,supplier_name,lead_time_days\nS,供应商,5\n",  # SKU 均引用同一供应商。
    }  # 返回独立可修改的文本字典。


def submit(client, path: str, headers: dict, files: dict[str, str] | None = None, **fields):  # 每次请求创建新的 multipart 上传体。
    inputs = dataset() if files is None else files  # 允许测试只改变某一份文件。
    data = {"name": "演示批次", "as_of_date": "2026-11-20", **fields}  # v5 批次不再接收安全天数或排期元数据。
    uploads = {name: (name, io.BytesIO(text.encode("utf-8")), "text/csv") for name, text in inputs.items()}  # 保留文件名与真实字节流。
    return client.post(path, headers=headers, data=data, files=uploads)  # 通过真实 HTTP 请求测试解析器。


def test_preflight_import_history_switch_and_missing_semantics(client):  # 验收预检、导入、重复导入和原子切换。
    headers = sign_in(client)  # 登录后获得当前会话的安全头。
    with Session(engine) as db:  # 记录预检前已存在的批次数。
        before = db.scalar(select(func.count()).select_from(ImportBatch))  # 对比预检前后的持久化结果。
    checked = submit(client, "/api/import-batches/validate", headers)  # 提交四份合法 CSV 预检。
    assert checked.status_code == 200 and checked.json()["data"]["valid"] is True  # 预检成功。
    assert set(checked.json()["data"]["files"]) == set(dataset())  # 只接受四类业务文件。
    with Session(engine) as db:  # 验证预检不写入数据库。
        assert db.scalar(select(func.count()).select_from(ImportBatch)) == before  # 预检没有副作用。
    first = submit(client, "/api/import-batches", headers)  # 创建第一个批次。
    assert first.status_code == 200, first.text  # 成功导入整套 CSV。
    first_id = first.json()["data"]["batch_id"]  # 保存首批 ID 用于回查。
    assert first.json()["data"]["current_batch_id"] == first_id  # 首批自动切换为当前批次。
    changed = dataset()  # 同 SKU 产生新批次而非覆盖旧数据。
    changed["daily_sales.csv"] = changed["daily_sales.csv"].replace("2026-11-20,0", "2026-11-20,3")  # 第二批销售量变成三件。
    second = submit(client, "/api/import-batches", headers, changed)  # 再次导入相同 SKU。
    assert second.status_code == 200, second.text  # 同 SKU 在不同批次可以重复使用。
    second_id = second.json()["data"]["batch_id"]  # 保存新批次编号。
    listed = client.get("/api/import-batches", params={"page": 1, "page_size": 1})  # 请求分页历史。
    assert listed.status_code == 200 and listed.json()["meta"]["total"] == before + 2  # 返回总数和限定页大小。
    item = listed.json()["data"]["items"][0]  # 最新批次排在最前面。
    assert item["id"] == second_id and item["is_current"] is True  # 后续导入也自动切换。
    assert item["as_of_date"] == "2026-11-20" and item["imported_at"]  # 返回基准日与导入时间。
    assert item["sku_count"] == 2 and set(item["record_counts"]) == set(dataset())  # 批次只统计四类记录。
    with Session(engine) as db:  # 查询两个批次真正存储的原始行。
        assert [row.sold_units for row in db.scalars(select(DailySale).where(DailySale.batch_id == first_id))] == [0]  # 旧批次零销量保持不变。
        assert [row.sold_units for row in db.scalars(select(DailySale).where(DailySale.batch_id == second_id))] == [3]  # 新批次不累加旧销量。
        assert [row.available_units for row in db.scalars(select(Inventory).where(Inventory.batch_id == first_id))] == [0]  # 显式零库存存在。
        assert db.scalar(select(func.count()).select_from(Inventory).where(Inventory.batch_id == first_id)) == 1  # 缺失的 B 库存没有补行。
        assert db.scalar(select(func.count()).select_from(DailySale).where(DailySale.batch_id == first_id)) == 1  # 缺失的 B 销售没有补零。
    switched = client.put("/api/import-batches/current", headers=headers, json={"batch_id": first_id})  # 人工切换回旧批次。
    assert switched.status_code == 200 and switched.json()["data"]["current_batch_id"] == first_id  # 返回选中的当前批次。
    assert client.get("/api/import-batches").json()["data"]["current_batch_id"] == first_id  # 列表反映已提交指针。
    assert client.put("/api/import-batches/current", headers=headers, json={"batch_id": 99999999}).status_code == 404  # 不存在批次不可切换。
    assert client.get("/api/import-batches").json()["data"]["current_batch_id"] == first_id  # 失败切换不修改指针。


def test_invalid_files_and_revalidation_never_change_current(client):  # 验收无效文件及预检后换文件的回滚行为。
    headers = sign_in(client)  # 获取可用于写请求的 CSRF。
    baseline = submit(client, "/api/import-batches", headers)  # 创建稳定的当前批次。
    assert baseline.status_code == 200, baseline.text  # 确保回滚断言有基准。
    current_id = baseline.json()["data"]["batch_id"]  # 记住旧指针。
    cases = [  # 覆盖 PRD 中的阻断性错误。
        ("skus.csv", "A,STYLE,示例,黑,M,S,normal,2026-11-07\n", "DUPLICATE_KEY", "sku_code"),  # 重复 SKU 主键。
        ("inventory.csv", "A,-1\n", "INVALID_INTEGER", "available_units"),  # 负库存。
        ("skus.csv", "A,STYLE,示例,黑,M,S,invalid,2026-11-07\n", "INVALID_ENUM", "sale_status"),  # 非法状态。
        ("skus.csv", "A,STYLE,示例,黑,M,MISSING,normal,2026-11-07\n", "UNKNOWN_SUPPLIER", "supplier_code"),  # 悬空供应商。
        ("daily_sales.csv", "MISSING,2026-11-20,1,false\n", "UNKNOWN_SKU", "sku_code"),  # 悬空 SKU。
        ("inventory.csv", "A,1\n", "DUPLICATE_KEY", "sku_code"),  # 同批次库存重复行。
        ("daily_sales.csv", "A,2026-11-06,1,false\n", "DATE_OUT_OF_RANGE", "sale_date"),  # 超出销售窗口。
        ("daily_sales.csv", "A,2026-02-30,1,false\n", "INVALID_DATE", "sale_date"),  # 不存在的日历日期。
        ("daily_sales.csv", "A,2026-11-20,1,false\n", "DUPLICATE_KEY", "sku_code,sale_date"),  # 复合销售键重复。
        ("suppliers.csv", "S,重复供应商,3\n", "DUPLICATE_KEY", "supplier_code"),  # 供应商编号重复。
    ]  # 每个案例都应阻断整批导入。
    for filename, extra, code, field in cases:  # 使用相同的四文件基线分别测试。
        files = dataset()  # 新建不共享状态的有效数据。
        if code in {"INVALID_ENUM", "UNKNOWN_SUPPLIER"} and filename == "skus.csv":  # 修改现有 SKU，避免重复键掩盖跨文件问题。
            files[filename] = files[filename].replace("A,STYLE,示例,黑,M,S,normal,2026-11-07\n", extra)  # 保留一条业务键唯一的错误行。
        else:  # 其他情形追加一条新行即可触发目标错误。
            files[filename] += extra  # 添加一行有问题的数据。
        invalid = submit(client, "/api/import-batches", headers, files)  # 正式提交时再次校验全部文件。
        assert invalid.status_code == 422, invalid.text  # 任意问题阻断导入。
        assert any(error["file"] == filename and error["field"] == field and error["code"] == code and error["row"] >= 2 for error in invalid.json()["error"]["details"])  # 保留行列定位。
    missing = dataset()  # 创建缺失一份 CSV 的请求。
    del missing["inventory.csv"]  # 四份输入中缺少库存必须拒绝。
    assert any(error["code"] == "MISSING_FILE" for error in submit(client, "/api/import-batches", headers, missing).json()["error"]["details"])  # 缺文件应可定位。
    assert submit(client, "/api/import-batches/validate", headers).json()["data"]["valid"] is True  # 合法预检先通过。
    swapped = dataset()  # 在预检之后模拟替换上传文件。
    swapped["inventory.csv"] += "A,-1\n"  # 正式提交包含新增非法行。
    assert submit(client, "/api/import-batches", headers, swapped).status_code == 422  # 旧预检结果不能放行新文件。
    with Session(engine) as db:  # 检查没有任何半批次或指针变更。
        assert db.get(CurrentBatch, 1).batch_id == current_id  # 旧批次保持当前。
        assert db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.id > current_id)) == 0  # 所有失败请求都未留下批次。
        assert db.scalar(select(func.count()).select_from(SKU).where(SKU.batch_id > current_id)) == 0  # 也没有残留 SKU 数据。


def test_file_header_limits_and_metadata(client):  # 验证表头、日期、数字和上传大小限制。
    headers = sign_in(client)  # 通过认证和 CSRF 中间件。
    for name, value in (("as_of_date", "2026-02-30"), ("safety_days", "-1"), ("name", "")):  # 逐项提交错误的批次元信息。
        checked = submit(client, "/api/import-batches/validate", headers, **{name: value})  # 预检也校验元数据。
        assert checked.json()["data"]["valid"] is False  # 任一错误不允许正式导入。
        assert any(error["field"] == name for error in checked.json()["data"]["issues"])  # 指出具体表单字段。
    files = dataset()  # 检查 CSV 重复列名。
    files["inventory.csv"] = "sku_code,sku_code\nA,0\n"  # 非法表头不得被自动覆盖。
    assert any(error["code"] == "INVALID_HEADER" for error in submit(client, "/api/import-batches/validate", headers, files).json()["data"]["issues"])  # 报告表头错误。
    files = dataset()  # 检查文件大小的上限。
    files["inventory.csv"] += " " * (2 * 1024 * 1024)  # 构造超过两 MiB 的文件。
    assert any(error["code"] == "FILE_TOO_LARGE" for error in submit(client, "/api/import-batches/validate", headers, files).json()["data"]["issues"])  # 不读取无限上传内容。


def test_database_write_failure_rolls_back_batch_and_pointer(client):  # 模拟库存写入失败后的事务回滚。
    headers = sign_in(client)
    baseline = submit(client, "/api/import-batches", headers)
    assert baseline.status_code == 200, baseline.text
    old_id = baseline.json()["data"]["batch_id"]
    def fail_inventory(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO INVENTORY"):
            raise RuntimeError("模拟数据库写入失败")
    event.listen(engine, "before_cursor_execute", fail_inventory)
    try:
        with pytest.raises(RuntimeError, match="模拟数据库写入失败"):
            submit(client, "/api/import-batches", headers)
    finally:
        event.remove(engine, "before_cursor_execute", fail_inventory)
    with Session(engine) as db:
        assert db.get(CurrentBatch, 1).batch_id == old_id
        assert db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.id > old_id)) == 0
        assert db.scalar(select(func.count()).select_from(SKU).where(SKU.batch_id > old_id)) == 0
def test_removed_transit_csv_is_rejected_without_affecting_current_batch(client):
    headers = sign_in(client)
    baseline = submit(client, "/api/import-batches", headers)
    assert baseline.status_code == 200, baseline.text
    current_id = baseline.json()["data"]["batch_id"]
    files = dataset()
    files["in_transit.csv"] = "transit_id,sku_code,units,expected_arrival_date,transit_status\nT,A,4,2026-11-21,confirmed\n"
    checked = submit(client, "/api/import-batches/validate", headers, files)
    assert checked.status_code in {200, 400}  # 上传限制可先于行级预检拒绝第五个文件。
    if checked.status_code == 200:
        assert checked.json()["data"]["valid"] is False
        assert any(item["file"] in {"in_transit.csv", "batch"} and item["code"] in {"UNEXPECTED_FILE", "INVALID_FIELD"} for item in checked.json()["data"]["issues"])
    rejected = submit(client, "/api/import-batches", headers, files)
    assert rejected.status_code in {400, 422}
    with Session(engine) as db:
        assert db.get(CurrentBatch, 1).batch_id == current_id
        assert db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.id > current_id)) == 0



def test_new_sku_dates_persist_and_legacy_seven_columns_remain_unknown(client):
    headers = sign_in(client)
    fresh = submit(client, "/api/import-batches", headers)
    assert fresh.status_code == 200, fresh.text
    fresh_id = fresh.json()["data"]["batch_id"]
    old = dataset()
    old["skus.csv"] = "sku_code,style_code,style_name,color,size,supplier_code,sale_status\nA,STYLE,示例,黑,M,S,normal\nB,STYLE,示例,白,L,S,normal\n"
    legacy = submit(client, "/api/import-batches", headers, old)
    assert legacy.status_code == 200, legacy.text
    with Session(engine) as db:
        fresh_dates = {sku.sku_code: sku.start_sale_date for sku in db.scalars(select(SKU).where(SKU.batch_id == fresh_id))}
        legacy_dates = {sku.sku_code: sku.start_sale_date for sku in db.scalars(select(SKU).where(SKU.batch_id == legacy.json()["data"]["batch_id"]))}
    assert fresh_dates == {"A": date(2026, 11, 7), "B": date(2026, 11, 20)}
    assert legacy_dates == {"A": None, "B": None}


@pytest.mark.parametrize("value,code", [
    ("", "REQUIRED"), ("未知", "REQUIRED"), ("2026-02-30", "INVALID_DATE"),
    ("2026-11-21", "DATE_OUT_OF_RANGE"),
])
def test_new_sku_date_required_valid_and_not_after_batch(client, value, code):
    headers = sign_in(client)
    files = dataset()
    files["skus.csv"] = files["skus.csv"].replace("normal,2026-11-20\n", f"normal,{value}\n")
    checked = submit(client, "/api/import-batches/validate", headers, files)
    assert checked.status_code == 200 and checked.json()["data"]["valid"] is False
    assert any(item["file"] == "skus.csv" and item["row"] == 3 and item["field"] == "start_sale_date" and item["code"] == code for item in checked.json()["data"]["issues"])
    assert submit(client, "/api/import-batches", headers, files).status_code == 422


def test_sale_before_sku_start_date_rejected_in_preflight_and_import(client):
    headers = sign_in(client)
    files = dataset()
    files["skus.csv"] = files["skus.csv"].replace("normal,2026-11-07\n", "normal,2026-11-20\n")
    files["daily_sales.csv"] = files["daily_sales.csv"].replace("2026-11-20", "2026-11-19")
    checked = submit(client, "/api/import-batches/validate", headers, files)
    assert checked.status_code == 200 and checked.json()["data"]["valid"] is False
    assert any(item["file"] == "daily_sales.csv" and item["row"] == 2 and item["field"] == "sale_date" and item["code"] == "SALE_BEFORE_START_DATE" and "开始在售日期" in item["message"] for item in checked.json()["data"]["issues"])
    rejected = submit(client, "/api/import-batches", headers, files)
    assert rejected.status_code == 422
    assert any(item["code"] == "SALE_BEFORE_START_DATE" for item in rejected.json()["error"]["details"])


def test_import_authentication_origin_and_csrf(client):  # 新接口沿用已有的认证和浏览器来源保护。
    assert client.get("/api/import-batches").status_code == 401  # 匿名无法读取批次。
    assert submit(client, "/api/import-batches", ORIGIN).status_code == 401  # 匿名无法导入。
    headers = sign_in(client)  # 获得合法的 cookie 和防伪头。
    assert submit(client, "/api/import-batches/validate", ORIGIN).status_code == 403  # 缺 CSRF 不能预检上传。
    assert submit(client, "/api/import-batches", {**headers, "Origin": "https://invalid.example"}).status_code == 403  # 跨站来源无法写入。
    assert client.put("/api/import-batches/current", headers=ORIGIN, json={"batch_id": 1}).status_code == 403  # 切换也必须携带 CSRF。


def test_three_column_suppliers_select_v5_and_reject_schedule_columns(client):  # 现行契约固定三列供应商与 rule_version=5。
    headers = sign_in(client)  # 先获得授权。
    fresh = submit(client, "/api/import-batches", headers)  # 三列供应商导入。
    assert fresh.status_code == 200, fresh.text  # 合法批次可写入。
    fresh_id = fresh.json()["data"]["batch_id"]  # 回查版本与交期。
    with Session(engine) as db:  # 核对 ORM 原始值。
        batch = db.get(ImportBatch, fresh_id)  # 查询规则版本。
        supplier = db.scalar(select(Supplier).where(Supplier.batch_id == fresh_id))  # 查询交期。
        assert batch.rule_version == "5"  # 现行导入固定交期规则。
        assert supplier.lead_time_days == 5  # 三列交期原样存储。
        assert not hasattr(supplier, "plan_start_date")  # 模型不再暴露排期字段。
    listed = client.get("/api/import-batches").json()["data"]["items"]  # 列表同样不回写旧安全天数。
    assert next(item for item in listed if item["id"] == fresh_id)["rule_version"] == "5"  # 列表与库一致。
    assert "safety_days" not in next(item for item in listed if item["id"] == fresh_id)  # 响应不再携带安全天数。
    with Session(engine) as db:  # 记录失败前批次数。
        before = db.scalar(select(func.count()).select_from(ImportBatch))  # 预检与拒绝均不得写入。
    for supplier_header in (  # 旧五列、缺列、乱序都必须拒绝。
        "supplier_code,supplier_name,lead_time_days,plan_start_date,order_cycle_days",
        "supplier_code,supplier_name,lead_time_days,plan_start_date",
        "supplier_code,supplier_name,lead_time_days,order_cycle_days",
        "supplier_code,supplier_name,lead_time_days,order_cycle_days,plan_start_date",
    ):
        files = dataset()  # 每次独立构造。
        files["suppliers.csv"] = supplier_header + "\nS,供应商,5,2026-11-13,7\n"  # 多余排期列不得兼容。
        checked = submit(client, "/api/import-batches/validate", headers, files)  # 不落库预检。
        assert any(item["file"] == "suppliers.csv" and item["row"] == 1 and item["code"] == "INVALID_HEADER" for item in checked.json()["data"]["issues"])  # 仅固定三列合法。
        assert submit(client, "/api/import-batches", headers, files).status_code == 422  # 正式导入阻断。
    zero_lead = dataset()  # 交期必须为正整数。
    zero_lead["suppliers.csv"] = "supplier_code,supplier_name,lead_time_days\nS,供应商,0\n"  # 零交期非法。
    assert any(item["file"] == "suppliers.csv" and item["field"] == "lead_time_days" and item["code"] == "INVALID_INTEGER" for item in submit(client, "/api/import-batches/validate", headers, zero_lead).json()["data"]["issues"])  # 精准定位。
    assert submit(client, "/api/import-batches", headers, zero_lead).status_code == 422  # 不创建半批次。
    assert any(item["field"] == "safety_days" and item["code"] == "INVALID_FIELD" for item in submit(client, "/api/import-batches/validate", headers, safety_days="0").json()["data"]["issues"])  # 表单不得再传安全天数。
    assert submit(client, "/api/import-batches", headers, safety_days="0").status_code == 422  # 元数据阻断。
    with Session(engine) as db:  # 所有失败不产生批次。
        assert db.scalar(select(func.count()).select_from(ImportBatch)) == before  # 保持事务原子性。
