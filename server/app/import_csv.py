"""解析并校验四份业务 CSV；预检与正式导入共用入口。"""  # 确保两条路径的判定口径一致。
import csv  # 使用标准库解析带引号的逗号分隔文本。
import io  # 将 UTF-8 文本包装为 CSV 流。
import re  # 严格验证数字与 ISO 日期的字面格式。
from datetime import date, timedelta  # 计算最近十四天的销售窗口。
from fastapi import Request  # 从 multipart 请求中取得字段和文件。
from starlette.datastructures import UploadFile  # 辨别真正的上传文件与普通表单字段。


COLUMNS = {  # 明确规定四份文件的列名及顺序。
    "skus.csv": ("sku_code", "style_code", "style_name", "color", "size", "supplier_code", "sale_status", "start_sale_date"),  # 有开始在售日期时可按自然日补零。
    "daily_sales.csv": ("sku_code", "sale_date", "sold_units", "stockout"),  # 逐日销量列。
    "inventory.csv": ("sku_code", "available_units"),  # 库存快照列。
    "suppliers.csv": ("supplier_code", "supplier_name", "lead_time_days"),  # 供应商只提供交期，备货天数在详情中选择。
}  # 结束 CSV 模板定义。
TEXT_LIMITS = {"sku_code": 80, "style_code": 80, "style_name": 200, "color": 80, "size": 80, "supplier_code": 80, "supplier_name": 200}  # 与数据库列长度保持一致。
INTEGER_FIELDS = {"sold_units": False, "available_units": False, "lead_time_days": True}  # 数量允许零，交期必须为正整数。
SALE_STATUSES = {"normal", "preorder", "discontinued", "season_end", "promotion_impact"}  # PRD 允许的销售状态。
MAX_BYTES = 2 * 1024 * 1024  # 每份上传最多两 MiB。
MAX_ROWS = 10000  # 每份上传最多一万条数据记录。
MAX_INTEGER = 2147483647  # 与数据库 Integer 的有符号上限一致。


def issue(file: str, row: int, field: str, code: str, message: str) -> dict:  # 构造可定位的问题对象。
    return {"file": file, "row": row, "field": field, "code": code, "message": message}  # 不回显上传内容。


def parse_date(value: str) -> date | None:  # 只接受完整的 YYYY-MM-DD 日期。
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):  # 排除带时间或不补零的写法。
        return None  # 把不合法输入交给上层生成定位信息。
    try:  # 防止如二月三十日一类日历错误。
        return date.fromisoformat(value)  # 转成数据库可存储的日期值。
    except ValueError:  # Python 日期构造拒绝越界日期。
        return None  # 不让原始异常泄漏到接口。


def validate_cell(file: str, row: int, field: str, value: str, as_of_date: date, problems: list[dict]) -> object:  # 校验并转换一个业务单元格。
    if field not in TEXT_LIMITS and field not in INTEGER_FIELDS and field not in {"sale_date", "start_sale_date", "stockout", "sale_status"} and len(value) > 100:  # 非日期类型限制异常长字段。
        problems.append(issue(file, row, field, "FIELD_TOO_LONG", "字段内容过长"))  # 拒绝超长数字、日期或枚举。
        return None  # 不继续解析异常输入。
    if not value or value in {"null", "-", "未知"}:  # 其他字段必须有实际值。
        problems.append(issue(file, row, field, "REQUIRED", "字段不能为空或使用缺失占位符"))  # 标识具体列。
        return None  # 无效行不会写入数据库。
    if field in TEXT_LIMITS:  # 文本字段检查与数据库一致的长度。
        if len(value) > TEXT_LIMITS[field] or any(ord(char) < 32 for char in value):  # 拒绝过长或控制字符。
            problems.append(issue(file, row, field, "INVALID_TEXT", "文本超长或含控制字符"))  # 避免异常字段进入数据库。
        return value  # 后续判断该行是否有问题。
    if field in INTEGER_FIELDS:  # 数量与交期统一转为整数。
        if not re.fullmatch(r"[0-9]+", value) or len(value) > 10 or int(value) > MAX_INTEGER or (INTEGER_FIELDS[field] and int(value) == 0):  # 禁止负数、小数、溢出及非法零值。
            problems.append(issue(file, row, field, "INVALID_INTEGER", "请输入范围内的非负整数或要求的正整数"))  # 返回列级错误。
            return None  # 不能存储无效整数。
        return int(value)  # 保留显式的零销量与零库存。
    if field in {"sale_date", "start_sale_date"}:  # 校验日期格式与业务窗口。
        parsed = parse_date(value)  # 首先转换格式和日历日期。
        if parsed is None:  # 非法日历日期无法比较。
            problems.append(issue(file, row, field, "INVALID_DATE", "日期必须为有效的 YYYY-MM-DD"))  # 标明日期字段。
        elif field == "sale_date" and (as_of_date.year == 1 or not as_of_date - timedelta(days=13) <= parsed <= as_of_date):  # 极早基准日与窗口外销售均拒绝。
            problems.append(issue(file, row, field, "DATE_OUT_OF_RANGE", "销售日期不在基准日的十四天窗口内"))  # 定位销售日期错误。
        elif field == "start_sale_date" and parsed > as_of_date:
            problems.append(issue(file, row, field, "DATE_OUT_OF_RANGE", "开始在售日期不能晚于批次基准日"))
        return parsed  # 即使越界也会整行舍弃。
    if field == "stockout":  # 布尔值只能使用约定的小写文本。
        if value not in {"true", "false"}:  # 不接受任意真值字符串。
            problems.append(issue(file, row, field, "INVALID_ENUM", "断货状态仅允许 true/false"))  # 给出合法枚举。
        return value == "true"  # 解析成布尔值供 ORM 保存。
    if field == "sale_status" and value not in SALE_STATUSES:  # 仅允许 PRD 的五个状态。
        problems.append(issue(file, row, field, "INVALID_ENUM", "销售状态不在允许范围内"))  # 阻断未知状态。
    return value  # 枚举合法时保持原字符串。


def parse_csv(file: str, upload: UploadFile, as_of_date: date, problems: list[dict], row_map: dict[int, int] | None = None) -> tuple[list[tuple[int, dict]], dict]:  # 逐文件解析并生成摘要。
    summary = {"file": file, "total_rows": 0, "valid_rows": 0, "error_rows": 0}  # 预检与导入统一返回行统计。
    raw = upload.file.read(MAX_BYTES + 1)  # 只读取上限外多一个字节，避免无限制内存占用。
    if len(raw) > MAX_BYTES:  # 单文件过大直接阻断。
        problems.append(issue(file, 0, "file", "FILE_TOO_LARGE", "文件超过 2 MiB"))  # 给出明确文件限制。
        return [], summary  # 不解析截断的数据。
    try:  # 必须使用严格的 UTF-8 解码。
        content = raw.decode("utf-8-sig")  # 兼容常见 UTF-8 BOM 而不改变业务内容。
    except UnicodeDecodeError:  # 拒绝其他编码与坏字节。
        problems.append(issue(file, 0, "file", "INVALID_ENCODING", "文件必须使用 UTF-8"))  # 标识编码问题。
        return [], summary  # 无法安全读取行号。
    rows: list[tuple[int, dict]] = []  # 保留实际 CSV 行号用于跨文件校验。
    seen: set[tuple] = set()  # 检查单文件内业务主键重复。
    try:  # csv strict 模式捕获不完整的引号结构。
        reader = csv.reader(io.StringIO(content, newline=""), strict=True)  # 正确支持引号、逗号和换行。
        header = next(reader, None)  # 第一行严格作为表头处理。
        if header is None:  # 空文件没有表头。
            problems.append(issue(file, 1, "header", "INVALID_HEADER", "缺少 CSV 表头"))  # 要求四份文件均有表头。
            return [], summary  # 不能继续解析。
        allowed_headers = (COLUMNS[file], COLUMNS[file][:-1]) if file == "skus.csv" else (COLUMNS[file],)  # 仅商品表保留无开始在售日期的七列兼容。
        if tuple(header) not in allowed_headers or len(header) != len(set(header)):  # 其他部分新增列、乱序或重复列一律拒绝。
            problems.append(issue(file, 1, "header", "INVALID_HEADER", "表头必须与模板一致且不可重复"))  # 阻止数据错列。
            return [], summary  # 表头不对时没有可靠字段含义。
        for cells in reader:  # 一次遍历全部数据行。
            line = row_map.get(reader.line_num, reader.line_num) if row_map is not None else reader.line_num  # 工作簿用实际行号，CSV 保持原始物理行号。
            summary["total_rows"] += 1  # 包含有错误的行在总数内。
            if summary["total_rows"] > MAX_ROWS:  # 限制每份文件最多一万条。
                problems.append(issue(file, line, "file", "TOO_MANY_ROWS", "文件超过一万条数据行"))  # 不再继续消耗资源。
                break  # 后续行不参与解析。
            before = len(problems)  # 用于判断当前行是否有效。
            if len(cells) != len(header):  # 行列数不一致无法安全映射。
                problems.append(issue(file, line, "row", "COLUMN_COUNT", "数据行列数与表头不一致"))  # 定位格式问题。
                summary["error_rows"] += 1  # 记录这一行失败。
                continue  # 避免错误字段错位。
            parsed = {field: validate_cell(file, line, field, value, as_of_date, problems) for field, value in zip(header, cells)}  # 校验每个单元格。
            if file == "skus.csv" and len(header) == 7:
                parsed["start_sale_date"] = None  # 七列现行输入的开售日未知，不推断开始销售日。
            key_fields = {"skus.csv": ("sku_code",), "daily_sales.csv": ("sku_code", "sale_date"), "inventory.csv": ("sku_code",), "suppliers.csv": ("supplier_code",)}[file]  # 选择业务唯一键。
            key = tuple(parsed[field] for field in key_fields)  # 用已验证的值构建主键。
            if all(value is not None for value in key) and key in seen:  # 检测重复的真实业务键。
                problems.append(issue(file, line, ",".join(key_fields), "DUPLICATE_KEY", "文件内存在重复业务键"))  # 不覆盖前一行。
            if all(value is not None for value in key):  # 即使其他字段不合法也占用该业务键。
                seen.add(key)  # 后一行仍能发现重复。
            if len(problems) == before:  # 只保留所有字段都合法的行。
                rows.append((line, parsed))  # 后续进行跨文件关联检查。
                summary["valid_rows"] += 1  # 统计当前合法行。
            else:  # 当前行存在一个或多个字段错误。
                summary["error_rows"] += 1  # 统计错误行而非错误字段数。
    except csv.Error:  # 捕获不合法引号和 CSV 特殊结构。
        problems.append(issue(file, reader.line_num or 1, "row", "INVALID_CSV", "CSV 格式不合法"))  # 不返回原始文件内容。
        summary["error_rows"] += 1  # 摘要显示末尾格式错误。
    return rows, summary  # 返回经字段验证的记录和统计。


def validate_metadata(form, problems: list[dict]) -> tuple[dict, date | None]:  # CSV 与工作簿共用批次字段检查。
    metadata: dict = {}  # 保存校验成功的批次元信息。
    name = form.get("name")  # 读取批次名称。
    if not isinstance(name, str) or not name.strip() or len(name) > 120 or any(ord(char) < 32 for char in name):  # 名称有界且不可为空。
        problems.append(issue("batch", 0, "name", "INVALID_NAME", "批次名称不能为空且最多 120 字"))  # 不把原始名称回显。
    else:  # 合法名称直接记录。
        metadata["name"] = name  # 保留运营原始命名。
    raw_date = form.get("as_of_date")  # 读取日期字符串。
    as_of_date = parse_date(raw_date) if isinstance(raw_date, str) else None  # 严格检查日期格式。
    if as_of_date is None or as_of_date < date(1, 1, 14):  # 极早日期无法建立十四天销售窗口。
        problems.append(issue("batch", 0, "as_of_date", "INVALID_DATE", "基准日必须为有效的 YYYY-MM-DD 且具有完整销售窗口"))  # 定位元数据错误。
        as_of_date = None  # 后续解析使用安全替代日期。
    else:  # 日期合法才能做销售窗口检查。
        metadata["as_of_date"] = as_of_date  # 在导入事务中存为日期类型。
    return metadata, as_of_date


def validate_rule_metadata(metadata: dict) -> None:  # 现行导入固定使用备货目标规则版本。
    metadata["rule_version"] = "5"  # 不再按表头或表单字段分叉旧版本。


def validate_files(uploads: dict[str, UploadFile | None], as_of_date: date | None, problems: list[dict], row_maps: dict[str, dict[int, int]] | None = None) -> tuple[dict[str, list[dict]], dict[str, dict]]:  # 共用四份 CSV 的所有字段及跨文件校验。
    parsed: dict[str, list[dict]] = {}  # 保存四份经过字段校验的数据。
    summaries: dict[str, dict] = {}  # 保存四份文件的行统计。
    for filename in COLUMNS:  # 固定顺序处理全部必需文件。
        upload = uploads.get(filename)
        if not isinstance(upload, UploadFile) or upload.filename != filename:  # 不允许缺文件或错误文件名。
            problems.append(issue(filename, 0, "file", "MISSING_FILE", "必须上传对应名称的 CSV 文件"))  # 每份业务文件均为必需。
            parsed[filename] = []
            summaries[filename] = {"file": filename, "total_rows": 0, "valid_rows": 0, "error_rows": 0}
            continue
        entries, summaries[filename] = parse_csv(filename, upload, as_of_date or date(2000, 1, 1), problems, (row_maps or {}).get(filename))
        parsed[filename] = entries
    suppliers = {entry["supplier_code"] for _, entry in parsed["suppliers.csv"]}
    skus = {entry["sku_code"]: entry for _, entry in parsed["skus.csv"]}
    for row, entry in parsed["skus.csv"]:
        if entry["supplier_code"] not in suppliers:
            problems.append(issue("skus.csv", row, "supplier_code", "UNKNOWN_SUPPLIER", "找不到本批次的供应商"))
    for filename in ("daily_sales.csv", "inventory.csv"):
        for row, entry in parsed[filename]:
            sku = skus.get(entry["sku_code"])
            if sku is None:
                problems.append(issue(filename, row, "sku_code", "UNKNOWN_SKU", "找不到本批次的 SKU"))
            elif filename == "daily_sales.csv" and sku["start_sale_date"] is not None and entry["sale_date"] < sku["start_sale_date"]:
                problems.append(issue(filename, row, "sale_date", "SALE_BEFORE_START_DATE", "销售日期早于该 SKU 的开始在售日期"))
    return {filename: [entry for _, entry in parsed[filename]] for filename in COLUMNS}, summaries


async def validate_upload(request: Request) -> tuple[dict[str, list[dict]], dict[str, dict], list[dict], dict]:  # 在路由中共用表单解析及关联验证。
    form = await request.form(max_files=4, max_fields=3, max_part_size=MAX_BYTES)  # 限制表单文件数及普通字段大小。
    problems: list[dict] = []  # 收集所有可定位的阻断错误。
    allowed = {"name", "as_of_date", *COLUMNS}  # 备货天数不属于导入字段，不接收安全天数或计划排期。
    for key in set(form):  # 检查未知或重复的 multipart 字段。
        if key not in allowed or len(form.getlist(key)) != 1:  # 每一字段都只接受一个值。
            problems.append(issue("batch", 0, key, "INVALID_FIELD", "表单字段未知或重复"))  # 避免覆盖用户输入。
    metadata, as_of_date = validate_metadata(form, problems)
    records, summaries = validate_files({filename: form.get(filename) for filename in COLUMNS}, as_of_date, problems)
    validate_rule_metadata(metadata)  # 现行导入始终标记为备货目标规则。
    return records, summaries, problems, metadata  # 只有无错误时可提交全部记录。
