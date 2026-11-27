"""Bounded XLSX adapter: turn four worksheets into the existing CSV validation pipeline."""
import csv
import io
from datetime import date, datetime
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from fastapi import Request
from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from starlette.datastructures import UploadFile

from app.import_csv import COLUMNS, MAX_BYTES, MAX_ROWS, issue, parse_date, validate_files, validate_metadata, validate_rule_metadata

SHEETS = dict(zip(COLUMNS, ("商品尺码", "每日销售", "当前库存", "供应商交期")))
SNAPSHOT_SHEET = "批次信息"
SNAPSHOT_LABEL = "库存快照日期"
FIELD_LABELS = {
    "sku_code": "SKU编号", "style_code": "款式编号", "style_name": "款式名称",
    "color": "颜色", "size": "尺码", "supplier_code": "供应商编号",
    "sale_status": "在售状态", "start_sale_date": "开始在售日期", "sale_date": "销售日期", "sold_units": "销售件数",
    "stockout": "当日断货", "available_units": "可售库存",
    "supplier_name": "供应商名称", "lead_time_days": "补货交期天数",
    "file": "文件", "sheet": "工作表", "header": "表头", "row": "数据行",
    "name": "批次名称", "as_of_date": "基准日", "safety_days": "安全天数",
}
HEADERS = {filename: tuple(FIELD_LABELS[column] for column in columns) for filename, columns in COLUMNS.items()}
WORKBOOK_MAX_BYTES = 8 * 1024 * 1024
ZIP_MAX_BYTES = 24 * 1024 * 1024
ZIP_MAX_MEMBERS = 128
ZIP_MAX_RATIO = 200


def workbook_template() -> bytes:
    """Produce a clean, empty workbook with Chinese worksheet headers."""
    workbook = Workbook()
    try:
        workbook.remove(workbook.active)
        for filename, title in SHEETS.items():
            sheet = workbook.create_sheet(title)
            sheet.append(HEADERS[filename])
        sheet = workbook.create_sheet(SNAPSHOT_SHEET)
        sheet.append((SNAPSHOT_LABEL,))
        output = io.BytesIO()
        workbook.save(output)
        return output.getvalue()
    finally:
        workbook.close()


def cell_text(cell) -> str:
    """Translate Excel scalar values into the same lexical input accepted by CSV."""
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    return str(value)


def snapshot_date(workbook, problems: list[dict]) -> date | None:
    """Read the optional explicit snapshot date without guessing from sales records."""
    if SNAPSHOT_SHEET not in workbook.sheetnames:
        return None  # Legacy four-sheet workbooks still require a manually supplied date.
    sheet = workbook[SNAPSHOT_SHEET]
    if sheet.max_column != 1 or sheet["A1"].value != SNAPSHOT_LABEL or sheet.max_row is None or sheet.max_row > 2:
        problems.append(issue(SNAPSHOT_SHEET, 1, SNAPSHOT_LABEL, "INVALID_SNAPSHOT", "批次信息须仅含 A1「库存快照日期」和 A2 日期"))
        return None
    cell = sheet["A2"]
    if cell.data_type in {"f", "e"} or (isinstance(cell.value, str) and cell.value.lstrip().startswith(("=", "+", "-", "@"))):
        problems.append(issue(SNAPSHOT_SHEET, 2, SNAPSHOT_LABEL, "UNSAFE_CELL", "库存快照日期不能使用公式或可执行文本"))
        return None
    value = cell_text(cell)
    parsed = parse_date(value)
    if parsed is None or parsed < date(1, 1, 14):
        problems.append(issue(SNAPSHOT_SHEET, 2, SNAPSHOT_LABEL, "INVALID_DATE", "请在 A2 填写有效的 YYYY-MM-DD 库存快照日期"))
        return None
    return parsed


def workbook_upload(upload: UploadFile, problems: list[dict]) -> tuple[dict[str, UploadFile], dict[str, dict[int, int]], date | None]:
    """Reject dangerous archives before parsing and serialize cells as ordinary CSV streams."""
    if not upload.filename or not upload.filename.lower().endswith(".xlsx"):
        problems.append(issue("workbook", 0, "file", "INVALID_WORKBOOK", "请上传 .xlsx 工作簿"))
        return {}, {}, None
    raw = upload.file.read(WORKBOOK_MAX_BYTES + 1)
    if len(raw) > WORKBOOK_MAX_BYTES:
        problems.append(issue("workbook", 0, "file", "FILE_TOO_LARGE", "工作簿超过 8 MiB"))
        return {}, {}, None
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if (len(members) > ZIP_MAX_MEMBERS or
                sum(info.file_size for info in members) > ZIP_MAX_BYTES or
                any(info.flag_bits & 1 or info.file_size > ZIP_MAX_BYTES or
                    info.file_size > ZIP_MAX_RATIO * max(1, info.compress_size) for info in members) or
                any(info.filename.startswith("/") or "\\" in info.filename or ".." in info.filename.split("/") or
                    info.filename.lower().endswith(("vbaproject.bin", ".vml")) or
                    info.filename.startswith("xl/externalLinks/") or
                    info.filename.startswith("xl/embeddings/") for info in members)):
                problems.append(issue("workbook", 0, "file", "UNSAFE_WORKBOOK", "工作簿压缩包超过安全限制"))
                return {}, {}, None
            if archive.testzip() is not None:
                raise BadZipFile("corrupt member")
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            if set(workbook.sheetnames) not in (set(SHEETS.values()), {*SHEETS.values(), SNAPSHOT_SHEET}):
                for title in SHEETS.values():
                    if title not in workbook.sheetnames:
                        problems.append(issue(title, 0, "sheet", "MISSING_SHEET", "缺少必需的工作表"))
                if any(title not in {*SHEETS.values(), SNAPSHOT_SHEET} for title in workbook.sheetnames):
                    problems.append(issue("workbook", 0, "sheet", "UNEXPECTED_SHEET", "工作簿包含未定义的工作表"))
                return {}, {}, None
            as_of_date = snapshot_date(workbook, problems)
            uploads: dict[str, UploadFile] = {}
            row_maps: dict[str, dict[int, int]] = {}
            for filename, title in SHEETS.items():
                sheet = workbook[title]
                if sheet.max_row is not None and sheet.max_row > MAX_ROWS + 1:
                    problems.append(issue(title, sheet.max_row, "sheet", "TOO_MANY_ROWS", "工作表超过一万条数据行"))
                    continue
                if sheet.max_column is not None and sheet.max_column > 256:
                    problems.append(issue(title, 1, "header", "INVALID_HEADER", "工作表列数过多"))
                    continue
                stream = io.StringIO(newline="")
                writer = csv.writer(stream)
                row_map = {}
                emitted = 0
                for row, cells in enumerate(sheet.iter_rows(), start=1):
                    if row > MAX_ROWS + 1:
                        problems.append(issue(title, row, "sheet", "TOO_MANY_ROWS", "工作表超过一万条数据行"))
                        break
                    if row > 1 and all(cell.value is None for cell in cells):
                        continue  # Empty spacer/formatting rows are not business records.
                    if any(cell.data_type in {"f", "e"} or
                           (isinstance(cell.value, str) and cell.value.lstrip().startswith(("=", "+", "-", "@"))) for cell in cells):
                        problems.append(issue(title, row, "row", "UNSAFE_CELL", "公式、错误单元格及可执行文本不可导入"))
                        continue
                    if row == 1:
                        actual_header = tuple(cell_text(cell) for cell in cells)
                        expected_headers = (HEADERS[filename], HEADERS[filename][:-1]) if filename == "skus.csv" else (HEADERS[filename],)  # 仅商品表兼容无开始在售日期的七列表头。
                        if actual_header not in expected_headers:
                            for index in range(max(len(actual_header), len(HEADERS[filename]))):
                                expected = HEADERS[filename][index] if index < len(HEADERS[filename]) else "无此列"
                                actual = actual_header[index] if index < len(actual_header) else ""
                                if actual != expected:
                                    shown = actual[:80] + ("…" if len(actual) > 80 else "")
                                    problems.append(issue(title, 1, "header", "INVALID_HEADER", f"第 {index + 1} 列应为「{expected}」，实际为「{shown or '空白'}」"))
                                    break
                            break
                        writer.writerow(COLUMNS[filename][:len(actual_header)])  # 保留旧七列 SKU 表头的语义，其余翻译为英文列名。
                    else:
                        writer.writerow([cell_text(cell) for cell in cells])
                    emitted += 1
                    row_map[emitted] = row
                    if stream.tell() > MAX_BYTES:
                        problems.append(issue(title, row, "file", "FILE_TOO_LARGE", "工作表转换后超过 2 MiB"))
                        break
                if any(item["file"] == title and item["code"] == "INVALID_HEADER" for item in problems):
                    continue
                payload = stream.getvalue().encode("utf-8")
                uploads[filename] = UploadFile(file=io.BytesIO(payload), filename=filename)
                row_maps[filename] = row_map
            return uploads, row_maps, as_of_date
        finally:
            workbook.close()
    except (BadZipFile, InvalidFileException, ParseError, ValueError, KeyError, OSError, EOFError, OverflowError, TypeError):
        problems.append(issue("workbook", 0, "file", "INVALID_WORKBOOK", "无法读取有效的 .xlsx 工作簿"))
        return {}, {}, None


async def inspect_workbook_date(request: Request) -> tuple[str | None, list[dict]]:
    """Read only the workbook's explicit snapshot date before the form is filled."""
    form = await request.form(max_files=1, max_fields=3, max_part_size=WORKBOOK_MAX_BYTES)
    problems: list[dict] = []
    for key in set(form):
        if key not in {"workbook", "name", "as_of_date"} or len(form.getlist(key)) != 1:
            problems.append(issue("workbook", 0, "file", "INVALID_FIELD", "只允许上传一份工作簿"))
    upload = form.get("workbook")
    if not isinstance(upload, UploadFile):
        problems.append(issue("workbook", 0, "file", "MISSING_FILE", "必须上传 .xlsx 工作簿"))
        return None, localize_workbook_issues(problems)
    _, _, snapshot = workbook_upload(upload, problems)
    return snapshot.isoformat() if snapshot is not None and not problems else None, localize_workbook_issues(problems)


async def validate_workbook_upload(request: Request) -> tuple[dict[str, list[dict]], dict[str, dict], list[dict], dict]:
    form = await request.form(max_files=1, max_fields=3, max_part_size=WORKBOOK_MAX_BYTES)
    problems: list[dict] = []
    for key in set(form):
        if key not in {"name", "as_of_date", "workbook"} or len(form.getlist(key)) != 1:
            problems.append(issue("batch", 0, key, "INVALID_FIELD", "表单字段未知或重复"))
    metadata, as_of_date = validate_metadata(form, problems)
    upload = form.get("workbook")
    if not isinstance(upload, UploadFile):
        problems.append(issue("workbook", 0, "file", "MISSING_FILE", "必须上传 .xlsx 工作簿"))
        uploads, row_maps, snapshot = {}, {}, None
    else:
        uploads, row_maps, snapshot = workbook_upload(upload, problems)
    if snapshot is not None and as_of_date is not None and snapshot != as_of_date:
        problems.append(issue(SNAPSHOT_SHEET, 2, SNAPSHOT_LABEL, "SNAPSHOT_DATE_MISMATCH", "填写的基准日与工作簿库存快照日期不一致"))
    # Failed archive/sheet parsing is already located; don't add four misleading CSV MISSING_FILE errors.
    if len(uploads) != len(COLUMNS):
        summaries = {name: {"file": name, "total_rows": 0, "valid_rows": 0, "error_rows": 0} for name in COLUMNS}
        return {}, summaries, localize_workbook_issues(problems), metadata
    csv_problems: list[dict] = []
    records, summaries = validate_files(uploads, as_of_date, csv_problems, row_maps)
    validate_rule_metadata(metadata)  # 工作簿与 CSV 共用固定交期规则版本。
    problems.extend({**item, "file": SHEETS[item["file"]]} if item["file"] in SHEETS else item for item in csv_problems)  # 元信息错误保持 batch 定位。
    return records, summaries, localize_workbook_issues(problems), metadata


def localize_workbook_issues(problems: list[dict]) -> list[dict]:
    """Translate XLSX error fields only; leave shared CSV validators unchanged."""
    return [
        {**item, "field": ",".join(FIELD_LABELS.get(field, field) for field in item["field"].split(","))}
        for item in problems
    ]
