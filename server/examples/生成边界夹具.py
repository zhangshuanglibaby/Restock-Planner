"""生成四文件边界夹具与可选的新工作簿；不覆盖已有二进制样例。"""  # 从参数生成可独立导入的构造数据。
import csv  # 使用标准 CSV 写入器保证列顺序和逗号转义一致。
import sys  # 可选地指定新的工作簿输出路径，避免覆盖已有二进制样例。
from datetime import date, timedelta  # 根据固定基准日生成十四天窗口。
from pathlib import Path  # 将输出路径限定在本脚本所在的示例目录。

ROOT = Path(__file__).resolve().parent  # 所有产物只写到 server/examples 下。
AS_OF = date(2026, 11, 19)  # PRD 的 T01–T16 均以这个营业结束日为快照基准。
HEADERS = {  # 严格保持导入校验器期望的字段及顺序。
    "skus.csv": ("sku_code", "style_code", "style_name", "color", "size", "supplier_code", "sale_status", "start_sale_date"),  # SKU 与开售日期。
    "daily_sales.csv": ("sku_code", "sale_date", "sold_units", "stockout"),  # 自然日销量与断货标记。
    "inventory.csv": ("sku_code", "available_units"),  # 基准日营业结束后的可售库存。
    "suppliers.csv": ("supplier_code", "supplier_name", "lead_time_days"),  # 供应商只输入交期，默认备货天数由规则决定。
}  # 表头集中维护，模板和每个批次保持完全一致。
CASES = {  # 参数依次是库存、有效日、日销量、状态、断货日数；旧案例只保留非在途输入。
    "T01": (8, 14, 2, "normal", 0),  # 交期前断货。
    "T02": (12, 14, 2, "normal", 0),  # 恰等于交期。
    "T03": (18, 14, 2, "normal", 0),  # 恰等于目标期。
    "T04": (20, 14, 2, "normal", 0),  # 超过目标期。
    "T05": (8, 14, 2, "normal", 0),  # 旧案例标识保留，但不再含在途。
    "T06": (8, 14, 2, "normal", 0),  # 旧案例标识保留，但不再含在途。
    "T07": (8, 14, 2, "normal", 0),  # 旧案例标识保留，但不再含在途。
    "T08": (8, 7, 2, "normal", 0),  # 上市已满十四天，缺行按零销量计算。
    "T09": (8, 6, 2, "normal", 0),  # 上市已满十四天，缺行按零销量计算。
    "T10": (8, 14, 0, "normal", 0),  # 正常零销量仍是有效记录。
    "T11": (8, 7, 2, "normal", 7),  # 其余七天有记录但标记断货。
    "T12": (8, 14, 2, "season_end", 0),  # 特殊经营状态阻断自动建议。
    "T13": (0, 14, 2, "normal", 0),  # 显式零库存不等于缺库存行。
    "T14": (None, 14, 2, "normal", 0),  # 完全省略库存行但仍能导入。
    "T15": (8, 14, 2, "normal", 0),  # 旧案例标识保留，但不再含在途。
    "T16-old": (8, 14, 2, "normal", 0),  # 先导入这一批并保留复核及对话。
    "T16-new": (20, 14, 2, "normal", 0),  # 再导入同一 SKU 证明新旧批次隔离。
    "B01-deadline": (8, 14, 2, "normal", 0),  # 旧案例标识保留，但不再含在途。
    "B02-exhaustion": (8, 14, 2, "normal", 0),  # 旧案例标识保留，但不再含在途。
    "B03-precision": (8, 7, 2, "normal", 0),  # 后面单独将七天销量调整为合计十五件。
}  # 旧版历史验收期望不可沿用这些重生成的无在途输入。
SHEETS = {"skus.csv": "商品尺码", "daily_sales.csv": "每日销售", "inventory.csv": "当前库存", "suppliers.csv": "供应商交期"}  # 中文表名顺序固定。
LABELS = {"skus.csv": ("SKU编号", "款式编号", "款式名称", "颜色", "尺码", "供应商编号", "在售状态", "开始在售日期"), "daily_sales.csv": ("SKU编号", "销售日期", "销售件数", "当日断货"), "inventory.csv": ("SKU编号", "可售库存"), "suppliers.csv": ("供应商编号", "供应商名称", "补货交期天数")}  # 工作簿与 CSV 字段逐列对应。
V3_CASES = {  # 目录名仅作历史定位；参数为库存，日均均为 140/14=10，交期固定两天。
    "V3-plan-40": 40,  # C=4、L=2、T=7，仍需按完整目标期补货。
    "V3-off-40": 40,  # 同库存同交期，任意基准日均可计算。
    "V3-plan-late-60": 40,  # 历史名称保留，不生成在途或排期列。
    "V3-off-rescue-30": 40,  # 历史名称保留，不生成在途救济。
    "V3-off-equal-R": 50,  # C=5，小于 L+T=9，仍需补货。
    "V3-off-equal-H": 120,  # C=12≥L+T=9，库存充足，Q=0。
    "V3-off-above-H": 121,  # C> L+T，库存充足，Q=0。
    "V3-plan-exhaustion": 40,  # 历史名称保留，不按仅交期缺口判断建议量。
    "V3-plan-deadline": 40,  # 历史名称保留，不按仅交期缺口判断建议量。
    "V3-plan-after-H": 40,  # 历史名称保留，目标期固定 L+T。
    "V3-plan-unknown": 40,  # 历史名称保留，目标期固定 L+T。
    "V3-plan-expired": 40,  # 历史名称保留，目标期固定 L+T。
}  # 不再写入 plan_start_date / order_cycle_days 等排期参数。

def write_set(folder: Path, names: list[str]) -> None:  # 一次写完整四文件批次，而不是从其他批次隐式补行。
    folder.mkdir(parents=True, exist_ok=True)  # 创建样例或某个边界批次的专属目录。
    headers = HEADERS  # 所有夹具使用同一现行四表输入契约。
    rows = {name: [] for name in headers}  # 四表分别写出表头和记录。
    rows["suppliers.csv"].append(("SUP-06", "项目构造供应商甲", 6))  # 交期六天直接驱动风险和参考量。
    for index, case in enumerate(names):  # 混合样例按案例生成多个 SKU，单例批次只生成一个。
        inventory, valid_days, sold, status, stockout_days = CASES[case]  # 从案例参数还原原始输入。
        sku = f"DEMO-{case}" if len(names) > 1 else "DEMO-BASE"  # T16 两批保持同一个业务 SKU。
        start_sale_date = (AS_OF - timedelta(days=6 if case == "B03-precision" else 13)).isoformat()  # 精度边界仅开售七天，其余案例保持完整窗口。
        rows["skus.csv"].append((sku, f"ST-{case}", "项目构造基础款", ("藏蓝", "米白", "深灰")[index % 3], ("S", "M", "L", "XL")[index % 4], "SUP-06", status, start_sale_date))  # 明示这些是演示记录。
        for offset in range(valid_days + stockout_days):  # 缺日保持缺行，按已开售自然日零销量计算。
            sales_date = (AS_OF - timedelta(days=(6 if case == "B03-precision" else 13) - offset)).isoformat()  # 精度案例从首售日开始，其余均在十四天窗口内。
            stockout = offset >= valid_days  # 后半段的断货记录不计入有效均值。
            units = 9 if stockout else (3 if case == "B03-precision" and offset == 6 else sold)  # 断货日的九件专用于验证排除；精度例的最后一天售三件。
            rows["daily_sales.csv"].append((sku, sales_date, units, "true" if stockout else "false"))  # 逐日保留真实有效性标记。
        if inventory is not None:  # T14 的缺行与 T13 的显式零库存分开处理。
            rows["inventory.csv"].append((sku, inventory))  # 库存只记录一次。
    for filename, header in headers.items():  # 四份文件都从所选版本表头定义写出。
        with (folder / filename).open("w", encoding="utf-8", newline="") as output:  # 无 BOM、标准 UTF-8 与可移植换行。
            writer = csv.writer(output, lineterminator="\n")  # 每条记录以换行结束。
            writer.writerow(header)  # 每份 CSV 都有合法表头。
            writer.writerows(rows[filename])  # 按构造好的原始记录写入，不预先计算风险。

def write_v3_boundary(name: str, inventory: int) -> None:  # 历史命名目录也按现行三列供应商契约独立成批。
    folder = ROOT / "boundaries" / name  # V3 前缀仅避免与 T/B 目录混淆，不表示排期规则。
    folder.mkdir(parents=True, exist_ok=True)  # 为四份 CSV 准备专属目录。
    sku = "DEMO-BASE"  # 相同 SKU 便于在不同批次间对照。
    rows = {  # 十四个完整有效日共售 140 件，每天十件。
        "skus.csv": [(sku, f"ST-{name}", "项目构造计划款", "藏蓝", "M", "SUP-V3", "normal", (AS_OF - timedelta(days=13)).isoformat())],  # 明示开售日期。
        "daily_sales.csv": [(sku, (AS_OF - timedelta(days=13 - index)).isoformat(), 10, "false") for index in range(14)],  # 基准日含首尾。
        "inventory.csv": [(sku, inventory)],  # 40/50/120/121 等边界库存。
        "suppliers.csv": [("SUP-V3", "项目构造供应商", 2)],  # 只写入交期，不写排期列。
    }  # 四份文件间外键保持一致。
    for filename, header in HEADERS.items():  # 按固定三列供应商字段顺序写出。
        with (folder / filename).open("w", encoding="utf-8", newline="") as output:  # CSV 使用 UTF-8、无 BOM。
            writer = csv.writer(output, lineterminator="\n")  # 每行统一 LF。
            writer.writerow(header)  # 写出四类输入的表头。
            writer.writerows(rows[filename])  # 不把计算结论伪装成原始输入。

def write_templates() -> None:  # 四类输入的空白模板与示例共用固定表头。
    folder = ROOT / "templates"  # 只在受管理的样例目录写文本。
    folder.mkdir(parents=True, exist_ok=True)  # 不依赖此前模板是否存在。
    for filename, header in HEADERS.items():  # 只生成四张业务表对应 CSV。
        with (folder / filename).open("w", encoding="utf-8", newline="") as output:  # 旧在途文件不在生成器管理范围。
            csv.writer(output, lineterminator="\n").writerow(header)  # 模板只有表头没有示例数据。

def write_workbook(csv_folder: Path, destination: Path) -> None:  # 从四份 CSV 生成新的中文工作簿，不修改现有文件。
    from openpyxl import Workbook  # 仅显式请求工作簿时加载依赖。
    if destination.exists():  # 防止误覆盖旧版二进制样例或用户修改的工作簿。
        raise FileExistsError(f"工作簿已存在，请选新的输出路径：{destination}")  # 不做危险的原地改写。
    workbook = Workbook()  # 创建独立的新文件。
    workbook.remove(workbook.active)  # 去掉默认空工作表。
    for filename, title in SHEETS.items():  # 按四表契约创建业务表。
        sheet = workbook.create_sheet(title)  # 使用规定的中文表名。
        sheet.append(LABELS[filename])  # 使用规定的中文列名与顺序。
        with (csv_folder / filename).open(encoding="utf-8", newline="") as source:  # 读取刚生成的 CSV。
            for row in list(csv.reader(source))[1:]:  # 跳过英文字段标题。
                sheet.append(tuple(value or None for value in row))  # CSV 空值映射为空单元格。
    snapshot = workbook.create_sheet("批次信息")  # 可选元数据表不计入四类业务输入。
    snapshot["A1"] = "库存快照日期"  # 日期标签与预填契约一致。
    snapshot["A2"] = AS_OF.isoformat()  # 使用同一基准日。
    try:  # 无论写入成功与否都释放工作簿。
        workbook.save(destination)  # 只写此前不存在的新工作簿。
    finally:  # 避免持有文件句柄。
        workbook.close()  # 关闭工作簿。

def main() -> None:  # 仅重建本目录内的四份 CSV 样例与边界；可选生成新的工作簿。
    write_templates()  # 保证空白模板同样使用新版四输入表头。
    write_set(ROOT / "sample", [f"T{number:02d}" for number in range(1, 16)])  # 混合样例使用三列供应商交期。
    for case in CASES:  # T01–T16 和 B01–B03 统一三列供应商契约。
        if case == "T16-old":  # T16 根目录是可直接导入的旧批次。
            write_set(ROOT / "boundaries" / "T16", [case])  # 满足 T01–T16 统一查找路径。
        elif case == "T16-new":  # 第二批单独保留四份文件，避免覆盖旧批次。
            write_set(ROOT / "boundaries" / "T16" / "new", [case])  # 同 SKU 的批次隔离。
        else:  # 单批测试和 B 额外边界案例保持目录名。
            write_set(ROOT / "boundaries" / case, [case])  # 每个目录使用统一现行四输入口径。
    for name, inventory in V3_CASES.items():  # 历史命名目录仍可独立导入。
        write_v3_boundary(name, inventory)  # 仅包含 SKU、销售、库存、三列供应商。
    if len(sys.argv) == 3 and sys.argv[1] == "--xlsx":  # 显式指定新文件路径时才写二进制。
        write_workbook(ROOT / "sample", Path(sys.argv[2]))  # 禁止覆盖任何已有样例。
    elif len(sys.argv) != 1:  # 参数错误时不声称已生成工作簿。
        raise SystemExit("用法：python3 -I server/examples/生成边界夹具.py [--xlsx 新工作簿路径]")  # 标明安全调用方式。

if __name__ == "__main__":  # 显式运行脚本才重建受管理夹具。
    main()  # 从项目根目录执行 python -I server/examples/生成边界夹具.py。
