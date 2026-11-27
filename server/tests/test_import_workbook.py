import csv
import io
import zipfile
from datetime import date

from openpyxl import Workbook, load_workbook
from sqlalchemy import event, func, select
import pytest
from sqlalchemy.orm import Session

from app.db import engine
from app.import_csv import COLUMNS
from app.import_workbook import FIELD_LABELS, HEADERS, SHEETS, SNAPSHOT_LABEL, SNAPSHOT_SHEET
from app.models import CurrentBatch, DailySale, ImportBatch, Inventory, SKU, Supplier
from test_import_batches import ORIGIN, dataset, sign_in


def xlsx(changes=None, english_headers=False, legacy_skus=False):
    source = dataset()
    if legacy_skus:
        source["skus.csv"] = "sku_code,style_code,style_name,color,size,supplier_code,sale_status\nA,STYLE,示例,黑,M,S,normal\nB,STYLE,示例,白,L,S,normal\n"
    workbook = Workbook()
    workbook.remove(workbook.active)
    for filename, title in SHEETS.items():
        sheet = workbook.create_sheet(title)
        rows = csv.reader(io.StringIO(source[filename]))
        expected_columns = COLUMNS[filename][:7] if legacy_skus and filename == "skus.csv" else COLUMNS[filename]
        assert tuple(next(rows)) == expected_columns
        sheet.append(expected_columns if english_headers else HEADERS[filename][:len(expected_columns)])
        for row in rows:
            sheet.append(row)
    if changes:
        changes(workbook)
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def submit(client, path, headers, payload=None, **fields):
    return client.post(path, headers=headers, data={"name": "工作簿批次", "as_of_date": "2026-11-20", **fields}, files={"workbook": ("import.xlsx", io.BytesIO(xlsx() if payload is None else payload), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})


def test_template_and_workbook_import_use_shared_csv_validation_and_database(client):
    assert client.get("/api/import-batches/workbook/template").status_code == 401
    headers = sign_in(client)
    template = client.get("/api/import-batches/workbook/template")
    assert template.status_code == 200
    assert template.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert "attachment" in template.headers["content-disposition"]
    workbook = load_workbook(io.BytesIO(template.content))
    assert workbook.sheetnames == [*SHEETS.values(), SNAPSHOT_SHEET]
    assert len(SHEETS) == 4 and len(workbook.sheetnames) == 5  # 四张业务表与一张批次信息表。
    assert "在途补货" not in workbook.sheetnames
    assert workbook[SNAPSHOT_SHEET]["A1"].value == SNAPSHOT_LABEL
    assert workbook[SNAPSHOT_SHEET]["A2"].value is None
    assert tuple(cell.value for cell in workbook["商品尺码"][1])[-1] == "开始在售日期"
    assert tuple(cell.value for cell in workbook["供应商交期"][1]) == ("供应商编号", "供应商名称", "补货交期天数")  # v5 模板只保留运营决策需要的交期。
    for filename, sheet_name in SHEETS.items():
        assert tuple(cell.value for cell in workbook[sheet_name][1]) == HEADERS[filename]
        assert HEADERS[filename] == tuple(FIELD_LABELS[column] for column in COLUMNS[filename])
        assert len(set(HEADERS[filename])) == len(HEADERS[filename])
    workbook.close()
    with Session(engine) as db:
        before = db.scalar(select(func.count()).select_from(ImportBatch))
    payload = xlsx()
    checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
    assert checked.status_code == 200, checked.text
    assert checked.json()["data"]["valid"] is True
    assert set(checked.json()["data"]["files"]) == set(COLUMNS)
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(ImportBatch)) == before
    imported = submit(client, "/api/import-batches/workbook", headers, payload)
    assert imported.status_code == 200, imported.text
    batch_id = imported.json()["data"]["batch_id"]
    assert imported.json()["data"]["current_batch_id"] == batch_id
    with Session(engine) as db:
        assert db.get(CurrentBatch, 1).batch_id == batch_id
        assert db.scalar(select(func.count()).select_from(SKU).where(SKU.batch_id == batch_id)) == 2
        assert db.scalar(select(Inventory.available_units).where(Inventory.batch_id == batch_id)) == 0
        assert db.scalar(select(DailySale.sold_units).where(DailySale.batch_id == batch_id)) == 0
        assert db.scalar(select(SKU.start_sale_date).where(SKU.batch_id == batch_id, SKU.sku_code == "A")) == date(2026, 11, 7)


def test_snapshot_inspection_prefill_and_matching_import(client):
    headers = sign_in(client)
    with Session(engine) as db:
        before = db.scalar(select(func.count()).select_from(ImportBatch))
    for value in ("2026-11-20", date(2026, 11, 20)):
        def with_snapshot(wb):
            wb.create_sheet(SNAPSHOT_SHEET).append([SNAPSHOT_LABEL])
            wb[SNAPSHOT_SHEET]["A2"] = value
        payload = xlsx(with_snapshot)
        inspected = submit(client, "/api/import-batches/workbook/inspect", headers, payload)
        assert inspected.status_code == 200, inspected.text
        assert inspected.json()["data"] == {"as_of_date": "2026-11-20", "issues": []}
        checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
        assert checked.status_code == 200 and checked.json()["data"]["valid"] is True
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(ImportBatch)) == before
    imported = submit(client, "/api/import-batches/workbook", headers, payload)
    assert imported.status_code == 200, imported.text
    with Session(engine) as db:
        assert db.get(ImportBatch, imported.json()["data"]["batch_id"]).as_of_date == date(2026, 11, 20)


def test_snapshot_mismatch_and_invalid_metadata_cannot_change_current_batch(client):
    headers = sign_in(client)
    with Session(engine) as db:
        before = db.scalar(select(func.count()).select_from(ImportBatch))
    original = submit(client, "/api/import-batches/workbook", headers)
    assert original.status_code == 200, original.text
    batch_id = original.json()["data"]["batch_id"]
    def with_snapshot(wb):
        wb.create_sheet(SNAPSHOT_SHEET).append([SNAPSHOT_LABEL])
        wb[SNAPSHOT_SHEET]["A2"] = "2026-11-19"
    payload = xlsx(with_snapshot)
    assert submit(client, "/api/import-batches/workbook/inspect", headers, payload).json()["data"]["as_of_date"] == "2026-11-19"
    checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
    assert any(p["file"] == SNAPSHOT_SHEET and p["row"] == 2 and p["field"] == SNAPSHOT_LABEL and p["code"] == "SNAPSHOT_DATE_MISMATCH" for p in checked.json()["data"]["issues"])
    rejected = submit(client, "/api/import-batches/workbook", headers, payload)
    assert rejected.status_code == 422
    assert any(p["code"] == "SNAPSHOT_DATE_MISMATCH" for p in rejected.json()["error"]["details"])
    with Session(engine) as db:
        assert db.get(CurrentBatch, 1).batch_id == batch_id
        assert db.scalar(select(func.count()).select_from(ImportBatch)) == before + 1


@pytest.mark.parametrize("value,code", [(None, "INVALID_DATE"), ("2026-02-30", "INVALID_DATE"), ("=TODAY()", "UNSAFE_CELL")])
def test_snapshot_date_must_be_explicit_and_valid(client, value, code):
    headers = sign_in(client)
    def invalid(wb):
        wb.create_sheet(SNAPSHOT_SHEET).append([SNAPSHOT_LABEL])
        if value is not None:
            wb[SNAPSHOT_SHEET]["A2"] = value
    payload = xlsx(invalid)
    inspected = submit(client, "/api/import-batches/workbook/inspect", headers, payload)
    assert inspected.status_code == 200
    assert inspected.json()["data"]["as_of_date"] is None
    assert any(p["file"] == SNAPSHOT_SHEET and p["code"] == code for p in inspected.json()["data"]["issues"])
    rejected = submit(client, "/api/import-batches/workbook", headers, payload)
    assert rejected.status_code == 422


def test_snapshot_sheet_structure_and_unexpected_sheets_are_rejected(client):
    headers = sign_in(client)
    for edit, file, code in (
        (lambda wb: (wb.create_sheet(SNAPSHOT_SHEET).append(["错误标题"]), setattr(wb[SNAPSHOT_SHEET]["A2"], "value", "2026-11-20")), SNAPSHOT_SHEET, "INVALID_SNAPSHOT"),
        (lambda wb: (wb.create_sheet(SNAPSHOT_SHEET).append([SNAPSHOT_LABEL]), setattr(wb[SNAPSHOT_SHEET]["A2"], "value", "2026-11-20"), setattr(wb[SNAPSHOT_SHEET]["B2"], "value", "额外字段")), SNAPSHOT_SHEET, "INVALID_SNAPSHOT"),
        (lambda wb: wb.create_sheet("其他工作表"), "workbook", "UNEXPECTED_SHEET"),
    ):
        inspected = submit(client, "/api/import-batches/workbook/inspect", headers, xlsx(edit))
        assert inspected.status_code == 200
        assert inspected.json()["data"]["as_of_date"] is None
        assert any(item["file"] == file and item["code"] == code for item in inspected.json()["data"]["issues"])


def test_legacy_workbook_inspection_requires_manual_date(client):
    headers = sign_in(client)
    response = submit(client, "/api/import-batches/workbook/inspect", headers, xlsx(legacy_skus=True))
    assert response.status_code == 200
    assert response.json()["data"] == {"as_of_date": None, "issues": []}
    imported = submit(client, "/api/import-batches/workbook", headers, xlsx(legacy_skus=True))
    assert imported.status_code == 200, imported.text
    with Session(engine) as db:
        assert {sku.start_sale_date for sku in db.scalars(select(SKU).where(SKU.batch_id == imported.json()["data"]["batch_id"]))} == {None}


def test_sheet_row_errors_revalidation_and_transactional_pointer(client):
    headers = sign_in(client)
    baseline = submit(client, "/api/import-batches/workbook", headers)
    assert baseline.status_code == 200, baseline.text
    old_id = baseline.json()["data"]["batch_id"]
    def invalid(wb):
        sheet = wb["每日销售"]
        sheet["B4"] = date(2026, 11, 20)
        sheet["A4"] = "MISSING"
        sheet["C4"] = 2
        sheet["D4"] = False
        wb["当前库存"]["B2"] = -1
    payload = xlsx(invalid)
    checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
    assert checked.status_code == 200 and checked.json()["data"]["valid"] is False
    assert any(p["file"] == "每日销售" and p["row"] == 4 and p["field"] == "SKU编号" and p["code"] == "UNKNOWN_SKU" for p in checked.json()["data"]["issues"])
    assert any(p["file"] == "当前库存" and p["row"] == 2 and p["field"] == "可售库存" and p["code"] == "INVALID_INTEGER" for p in checked.json()["data"]["issues"])
    rejected = submit(client, "/api/import-batches/workbook", headers, payload)
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "IMPORT_INVALID"
    assert any(p["file"] == "当前库存" and p["row"] == 2 and p["field"] == "可售库存" and p["code"] == "INVALID_INTEGER" for p in rejected.json()["error"]["details"])
    with Session(engine) as db:
        assert db.get(CurrentBatch, 1).batch_id == old_id
        assert db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.id > old_id)) == 0


def test_populated_chinese_workbook_imports_all_four_business_sheets(client):
    headers = sign_in(client)
    payload = xlsx()
    checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
    assert checked.status_code == 200 and checked.json()["data"]["valid"] is True, checked.text
    assert set(checked.json()["data"]["files"]) == set(COLUMNS)
    imported = submit(client, "/api/import-batches/workbook", headers, payload)
    assert imported.status_code == 200, imported.text
    batch_id = imported.json()["data"]["batch_id"]
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(SKU).where(SKU.batch_id == batch_id)) == 2
        assert db.scalar(select(func.count()).select_from(DailySale).where(DailySale.batch_id == batch_id)) == 1
        assert db.scalar(select(func.count()).select_from(Inventory).where(Inventory.batch_id == batch_id)) == 1
        assert db.scalar(select(func.count()).select_from(Supplier).where(Supplier.batch_id == batch_id)) == 1


def test_removed_transit_sheet_rejected_even_with_valid_four_business_sheets(client):
    headers = sign_in(client)
    def add_transit(wb):
        sheet = wb.create_sheet("在途补货")
        sheet.append(["在途单号", "SKU编号", "在途件数", "预计到货日期", "在途状态"])
        sheet.append(["T", "A", 4, date(2026, 11, 23), "confirmed"])
    payload = xlsx(add_transit)
    inspected = submit(client, "/api/import-batches/workbook/inspect", headers, payload)
    assert inspected.status_code == 200
    assert any(issue["code"] == "UNEXPECTED_SHEET" for issue in inspected.json()["data"]["issues"])
    checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
    assert checked.status_code == 200 and checked.json()["data"]["valid"] is False
    assert any(issue["code"] == "UNEXPECTED_SHEET" for issue in checked.json()["data"]["issues"])
    assert submit(client, "/api/import-batches/workbook", headers, payload).status_code == 422


def test_english_workbook_headers_rejected_on_each_sheet(client):
    headers = sign_in(client)
    for filename, title in SHEETS.items():
        def replace_header(wb):
            for column, label in enumerate(COLUMNS[filename], start=1):
                wb[title].cell(1, column, label)
        payload = xlsx(replace_header)
        checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
        assert checked.status_code == 200 and checked.json()["data"]["valid"] is False
        issues = checked.json()["data"]["issues"]
        assert any(p["file"] == title and p["row"] == 1 and p["field"] == "表头" and p["code"] == "INVALID_HEADER" and "第 1 列" in p["message"] and f"应为「{HEADERS[filename][0]}」" in p["message"] and f"实际为「{COLUMNS[filename][0]}」" in p["message"] for p in issues)
        rejected = submit(client, "/api/import-batches/workbook", headers, payload)
        assert rejected.status_code == 422
        assert any(p["file"] == title and p["field"] == "表头" and p["code"] == "INVALID_HEADER" for p in rejected.json()["error"]["details"])


def test_chinese_workbook_header_typos_duplicates_missing_and_reordering_block_import(client):
    headers = sign_in(client)
    with Session(engine) as db:
        before = db.scalar(select(func.count()).select_from(ImportBatch))
    changes = (
        lambda wb: setattr(wb["商品尺码"]["B1"], "value", "款式编好"),
        lambda wb: setattr(wb["商品尺码"]["B1"], "value", "SKU编号"),
        lambda wb: setattr(wb["商品尺码"]["B1"], "value", None),
        lambda wb: (setattr(wb["商品尺码"]["A1"], "value", "款式编号"), setattr(wb["商品尺码"]["B1"], "value", "SKU编号")),
    )
    for change in changes:
        payload = xlsx(change)
        checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
        assert checked.status_code == 200 and checked.json()["data"]["valid"] is False
        issues = checked.json()["data"]["issues"]
        assert any(p["file"] == "商品尺码" and p["row"] == 1 and p["field"] == "表头" and "第 " in p["message"] and "应为「" in p["message"] and "实际为「" in p["message"] for p in issues)
        rejected = submit(client, "/api/import-batches/workbook", headers, payload)
        assert rejected.status_code == 422
        assert any(p["file"] == "商品尺码" and p["code"] == "INVALID_HEADER" for p in rejected.json()["error"]["details"])
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(ImportBatch)) == before


def test_workbook_composite_key_error_uses_chinese_field_names(client):
    headers = sign_in(client)
    def duplicate_sale(wb):
        wb["每日销售"].append(["A", "2026-11-20", 1, False])
    checked = submit(client, "/api/import-batches/workbook/validate", headers, xlsx(duplicate_sale))
    assert checked.status_code == 200 and not checked.json()["data"]["valid"]
    assert any(p["file"] == "每日销售" and p["field"] == "SKU编号,销售日期" and p["code"] == "DUPLICATE_KEY" for p in checked.json()["data"]["issues"])


def test_formula_invalid_sheet_headers_and_archive_limits(client):
    headers = sign_in(client)
    for edit, code, title in (
        (lambda wb: setattr(wb["商品尺码"]["A2"], "value", "=1+1"), "UNSAFE_CELL", "商品尺码"),
        (lambda wb: setattr(wb["每日销售"]["B2"], "value", "=TODAY()"), "UNSAFE_CELL", "每日销售"),
        (lambda wb: setattr(wb["供应商交期"]["A1"], "value", "wrong"), "INVALID_HEADER", "供应商交期"),
        (lambda wb: wb.remove(wb["当前库存"]), "MISSING_SHEET", "当前库存"),
    ):
        result = submit(client, "/api/import-batches/workbook/validate", headers, xlsx(edit))
        assert result.status_code == 200, result.text
        assert any(p["code"] == code and p["file"] == title for p in result.json()["data"]["issues"])
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", "x" * (25 * 1024 * 1024))
    for payload, code in ((b"not a zip", "INVALID_WORKBOOK"), (zip_buffer.getvalue(), "UNSAFE_WORKBOOK"), (b"x" * (8 * 1024 * 1024 + 1), "FILE_TOO_LARGE")):
        result = submit(client, "/api/import-batches/workbook/validate", headers, payload)
        assert result.status_code == 200, result.text
        assert any(p["file"] == "workbook" and p["code"] == code for p in result.json()["data"]["issues"])


def test_workbook_database_write_failure_rolls_back(client):
    headers = sign_in(client)
    baseline = submit(client, "/api/import-batches/workbook", headers)
    assert baseline.status_code == 200, baseline.text
    old_id = baseline.json()["data"]["batch_id"]
    payload = xlsx()
    def fail_inventory(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO INVENTORY"):
            raise RuntimeError("模拟数据库写入失败")
    event.listen(engine, "before_cursor_execute", fail_inventory)
    try:
        with pytest.raises(RuntimeError, match="模拟数据库写入失败"):
            submit(client, "/api/import-batches/workbook", headers, payload)
    finally:
        event.remove(engine, "before_cursor_execute", fail_inventory)
    with Session(engine) as db:
        assert db.get(CurrentBatch, 1).batch_id == old_id
        assert db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.id > old_id)) == 0
        assert db.scalar(select(func.count()).select_from(SKU).where(SKU.batch_id > old_id)) == 0


@pytest.mark.parametrize("value,code", [(None, "REQUIRED"), ("2026-02-30", "INVALID_DATE"), ("2026-11-21", "DATE_OUT_OF_RANGE")])
def test_workbook_start_date_required_and_bounded(client, value, code):
    headers = sign_in(client)
    def change(wb):
        wb["商品尺码"]["H3"] = value
    payload = xlsx(change)
    checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
    assert checked.status_code == 200 and checked.json()["data"]["valid"] is False
    assert any(p["file"] == "商品尺码" and p["row"] == 3 and p["field"] == "开始在售日期" and p["code"] == code for p in checked.json()["data"]["issues"])
    assert submit(client, "/api/import-batches/workbook", headers, payload).status_code == 422


def test_workbook_sales_before_start_date_rejected(client):
    headers = sign_in(client)
    def change(wb):
        wb["商品尺码"]["H2"] = date(2026, 11, 20)
        wb["每日销售"]["B2"] = date(2026, 11, 19)
    payload = xlsx(change)
    checked = submit(client, "/api/import-batches/workbook/validate", headers, payload)
    assert checked.status_code == 200 and checked.json()["data"]["valid"] is False
    assert any(p["file"] == "每日销售" and p["row"] == 2 and p["field"] == "销售日期" and p["code"] == "SALE_BEFORE_START_DATE" for p in checked.json()["data"]["issues"])
    rejected = submit(client, "/api/import-batches/workbook", headers, payload)
    assert rejected.status_code == 422
    assert any(p["code"] == "SALE_BEFORE_START_DATE" for p in rejected.json()["error"]["details"])


def test_workbook_auth_csrf_and_metadata(client):
    assert submit(client, "/api/import-batches/workbook", ORIGIN).status_code == 401
    headers = sign_in(client)
    assert submit(client, "/api/import-batches/workbook/inspect", ORIGIN).status_code == 403
    assert submit(client, "/api/import-batches/workbook/inspect", headers).status_code == 200
    assert submit(client, "/api/import-batches/workbook/inspect", {**headers, "Origin": "https://invalid.example"}).status_code == 403
    assert submit(client, "/api/import-batches/workbook/validate", ORIGIN).status_code == 403
    assert submit(client, "/api/import-batches/workbook", {**headers, "Origin": "https://invalid.example"}).status_code == 403
    result = submit(client, "/api/import-batches/workbook/validate", headers, safety_days="-1")
    assert result.status_code == 200 and not result.json()["data"]["valid"]
    assert any(p["code"] == "INVALID_FIELD" for p in result.json()["data"]["issues"])


def test_workbook_imports_rule_version_five_and_rejects_extra_supplier_columns(client):  # 工作簿三列供应商固定 rule_version=5。
    headers = sign_in(client)  # 登录并获取 CSRF。
    imported = submit(client, "/api/import-batches/workbook", headers, xlsx())  # 标准三列模板。
    assert imported.status_code == 200, imported.text  # 正式导入成功。
    with Session(engine) as db:  # 验证 ORM 原始值。
        batch_id = imported.json()["data"]["batch_id"]  # 定位刚提交批次。
        batch = db.get(ImportBatch, batch_id)  # 查询规则版本。
        supplier = db.scalar(select(Supplier).where(Supplier.batch_id == batch_id))  # 查询交期。
        assert batch.rule_version == "5"  # 工作簿与 CSV 共用交期规则。
        assert supplier.lead_time_days == 5  # 三列交期原样存储。
        assert not hasattr(supplier, "plan_start_date")  # 模型不再保留排期列。
    for value in ("计划起始日", "其他标题"):  # 额外第四列表头一律拒绝。
        def change(wb, label=value):  # 默认参数绑定当前循环值。
            wb["供应商交期"]["D1"] = label  # 不影响前三列合法表头。
        checked = submit(client, "/api/import-batches/workbook/validate", headers, xlsx(change))  # 预检阻断。
        assert any(p["file"] == "供应商交期" and p["row"] == 1 and p["field"] == "表头" and p["code"] == "INVALID_HEADER" for p in checked.json()["data"]["issues"])  # 定位到供应商表。
        assert submit(client, "/api/import-batches/workbook", headers, xlsx(change)).status_code == 422  # 正式导入阻断。
    def zero_lead(wb):  # 交期必须为正整数。
        wb["供应商交期"]["C2"] = 0  # 零交期非法。
    assert any(p["file"] == "供应商交期" and p["field"] == "补货交期天数" and p["code"] == "INVALID_INTEGER" for p in submit(client, "/api/import-batches/workbook/validate", headers, xlsx(zero_lead)).json()["data"]["issues"])  # 中文定位。
    assert any(p["field"] == "安全天数" and p["code"] == "INVALID_FIELD" for p in submit(client, "/api/import-batches/workbook/validate", headers, xlsx(), safety_days="0").json()["data"]["issues"])  # 不得提交安全天数。
