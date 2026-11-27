"""按批次计算 SKU 的交期风险与参考补货量。"""
from collections import defaultdict  # 按 SKU 汇总销售和复核记录。
from datetime import date, timedelta  # 构造销售窗口及交期目标日。
from fractions import Fraction  # 全程保留日均和覆盖天数的原始精度。
from sqlalchemy import select  # 查询同批次业务记录。
from sqlalchemy.orm import Session  # 标注数据库会话类型。
from app.models import DailySale, ImportBatch, Inventory, Review, SKU, Supplier  # 读取决策需要的同批次快照。
from app.reviews import review_data  # 列表和详情共享复核序列化口径。


RISK_ORDER = {"需人工核查": 0, "存在断货风险": 1, "库存偏紧": 2, "需要补货": 3, "均值参考性弱": 4, "库存充足": 5}  # 仅使用现行风险分类。
DEFAULT_STOCK_DAYS = 7  # 列表和详情默认备货天数一致。


def fraction_text(value: Fraction) -> str:  # 将精确分数转成稳定 JSON 文本。
    return str(value.numerator) if value.denominator == 1 else f"{value.numerator}/{value.denominator}"  # 整数不显示分母。


def ceil_fraction(value: Fraction) -> int:  # 不经浮点数完成数学向上取整。
    return -(-value.numerator // value.denominator)  # 保留边界精度。


def average_two_decimals(value: Fraction) -> str:  # 仅供列表展示，按十进制四舍五入到两位小数。
    hundredths = (200 * value.numerator + value.denominator) // (2 * value.denominator)
    return f"{hundredths // 100}.{hundredths % 100:02d}"  # 字符串保留末尾的零，不参与计算。


def warning(code: str, message: str) -> dict:  # 统一构造前端可展示的业务提示。
    return {"code": code, "message": message}  # 稳定代码供页面选择中文解释。


def project_lead_time_risk(end: date, inventory_units: int, units: int, days: int, lead: int) -> dict:  # 推演交期内现货余额。
    first_nonpositive = max(1, (inventory_units * days + units - 1) // units)  # 首次满足余额小于等于零的日偏移。
    first_negative = max(1, inventory_units * days // units + 1)  # 首次满足余额小于零的日偏移。
    balance = lambda offset: Fraction(inventory_units * days - offset * units, days)  # 使用整数比值保持精度。
    on_date = lambda offset: date.fromordinal(end.toordinal() + offset).isoformat()  # 基准日之后按自然日定位。
    nonpositive_in_horizon = first_nonpositive if first_nonpositive <= lead else None  # 只关注交期目标日以内。
    negative_in_horizon = first_negative if first_negative <= lead else None  # 只关注交期目标日以内。
    daily = [{"date": on_date(offset), "balance_raw": fraction_text(balance(offset))} for offset in range(1, min(lead, 90) + 1)]  # 明细最多展示九十天。
    intervals = [{"start_date": on_date(1), "end_date": on_date(lead), "start_balance_raw": fraction_text(balance(1)), "end_balance_raw": fraction_text(balance(lead)), "first_nonpositive_date": on_date(first_nonpositive) if nonpositive_in_horizon is not None else None, "first_negative_date": on_date(first_negative) if negative_in_horizon is not None else None}]  # 分段证据覆盖完整交期。
    return {"first_negative_date": on_date(first_negative) if negative_in_horizon is not None else None, "first_negative_balance_raw": fraction_text(balance(first_negative)) if negative_in_horizon is not None else None, "first_nonpositive_date": on_date(first_nonpositive) if nonpositive_in_horizon is not None else None, "first_nonpositive_balance_raw": fraction_text(balance(first_nonpositive)) if nonpositive_in_horizon is not None else None, "intervals": intervals, "daily_balances": daily, "daily_balances_truncated": lead > 90}  # 返回可复算证据。


def calculate_decision(batch: ImportBatch, sku: SKU, sales: list[DailySale], inventory: Inventory | None, supplier: Supplier | None, stock_days: int = DEFAULT_STOCK_DAYS) -> tuple[dict, Fraction | None]:  # 同一服务计算默认与自选备货天数。
    if batch.rule_version != "5":
        raise ValueError("旧版补货批次已停用，请导入现行规则数据")
    if not isinstance(stock_days, int) or isinstance(stock_days, bool) or stock_days < 1 or stock_days > 365:
        raise ValueError("备货天数必须为 1 至 365 的整数")
    end = batch.as_of_date  # 基准日代表当日营业结束后的库存快照。
    sale_start = getattr(sku, "start_sale_date", None)  # 未填写开始在售日期时保守处理销售缺行。
    window_start = date.fromordinal(max(1, end.toordinal() - 13))  # 最多观察十四个自然日。
    start = max(window_start, sale_start) if sale_start is not None else window_start  # 开售前日期不进入窗口。
    observed = {row.sale_date: row for row in sales if start <= row.sale_date <= end}  # 只使用本窗口的记录。
    stockout_days = sum(row.stockout for row in observed.values())  # 断货日不代表正常需求。
    missing_days = max(0, (end - start).days + 1 - len(observed))  # 记录窗口内缺少的自然日。
    units = sum(row.sold_units for row in observed.values() if not row.stockout)  # 有效销量排除断货日。
    days = (end - start).days + 1 - stockout_days if sale_start is not None else len(observed) - stockout_days  # 已知开售日时缺行按零销量计日。
    notices: list[dict] = []  # 非阻断说明与阻断原因统一返回。
    if missing_days and sale_start is None:  # 未知开售日不能猜测缺行发生在售前还是售后。
        notices.append(warning("MISSING_SALES_DAYS", f"销售窗口缺少 {missing_days} 天记录，缺行未按零销量处理"))  # 保留保守口径说明。
    elif missing_days:  # 已知开售日期时缺行可以透明补零。
        notices.append(warning("INFERRED_ZERO_SALES_DAYS", f"开始在售后 {missing_days} 天未导出销售记录，已按 0 件计入日均销量"))  # 告知运营推定来源。
    if sale_start is not None and (end - start).days + 1 < 7:  # 新品短窗口仍可计算。
        notices.append(warning("SHORT_SALES_WINDOW", f"开始在售仅 {(end - start).days + 1} 天，销量样本期较短，请复核建议"))  # 提醒人工谨慎判断。
    if stockout_days:  # 明确说明有效日减少原因。
        notices.append(warning("STOCKOUT_DAYS", f"已排除 {stockout_days} 个断货日的销量"))  # 不把断货销量当正常需求。
    lead = supplier.lead_time_days if supplier else None  # 同批次供应商交期决定到货前风险与补货目标。
    deadline = None  # 非法目标期保持空值而不是伪造日期。
    try:  # 超大交期可能超出日期可表示范围。
        if lead is not None and lead > 0:
            deadline = date.fromordinal(end.toordinal() + lead)  # 交期目标日从库存快照之后起算。
    except (OverflowError, ValueError):
        notices.append(warning("INVALID_HORIZON", "交期目标日超出可表示的日期范围，请人工核查"))  # 明确阻断原因。
    blockers: list[dict] = []  # 存放不允许形成确定数量的原因。
    if sku.sale_status != "normal":  # 特殊经营状态不能套用常规销量。
        blockers.append(warning("SPECIAL_SALE_STATUS", f"经营状态为 {sku.sale_status}，请人工核查"))  # 交给运营判断。
    if inventory is None:  # 缺库存不能解释为零件。
        blockers.append(warning("MISSING_INVENTORY", "缺少该 SKU 的库存记录，请人工核查"))  # 阻止错误数量。
    elif inventory.available_units < 0:  # 防御未经过导入校验的数据。
        blockers.append(warning("INVALID_INVENTORY", "库存为负数，请人工核查"))  # 不继续计算。
    if lead is None or lead <= 0:  # 没有合法交期就没有目标期。
        blockers.append(warning("MISSING_LEAD_TIME", "供应商交期缺失或不合法，请人工核查"))  # 不猜测默认交期。
    if deadline is None:  # 无法构造目标日时拒绝确定数量。
        blockers.append(warning("INVALID_HORIZON", "交期目标日无法计算，请人工核查"))  # 与日期边界保持一致。
    if sale_start is None and days < 7:  # 缺少开始在售日期时不能可靠解释短窗口缺行。
        blockers.append(warning("INSUFFICIENT_VALID_DAYS", f"有效销售日仅 {days} 天，不足 7 天，请人工核查"))  # 不推断缺日语义。
    if sale_start is not None and days == 0:  # 全部断货时无法求真实日均需求。
        blockers.append(warning("NO_VALID_SALES_DAYS", "销售窗口内没有非断货日，请人工核查"))  # 不将断货误判为零需求。
    notices.extend(blockers)  # 页面统一展示全部说明。
    average = Fraction(units, days) if days else None  # 有效日均保留精确分数。
    sales_items = []  # 详情同时呈现记录行和推定零销量日。
    if sale_start is None:
        sales_items = [{"sale_date": row.sale_date.isoformat(), "sold_units": row.sold_units, "stockout": row.stockout, "included": not row.stockout, "inferred_zero": False} for row in sorted(observed.values(), key=lambda row: row.sale_date)]  # 未知开售日不制造缺行。
    else:
        for offset in range((end - start).days + 1):  # 按自然日补齐已知在售窗口。
            day = start + timedelta(days=offset)  # 当前窗口日期。
            row = observed.get(day)  # 缺行按零销量未断货解释。
            sales_items.append({"sale_date": day.isoformat(), "sold_units": row.sold_units if row else 0, "stockout": row.stockout if row else False, "included": not row.stockout if row else True, "inferred_zero": row is None})  # 标记推定来源。
    result = {"batch_id": batch.id, "as_of_date": end.isoformat(), "rule_version": batch.rule_version, "sku_code": sku.sku_code, "style_code": sku.style_code, "style_name": sku.style_name, "color": sku.color, "size": sku.size, "sale_status": sku.sale_status, "start_sale_date": sale_start.isoformat() if sale_start else None, "supplier_code": sku.supplier_code, "supplier_name": supplier.supplier_name if supplier else None, "lead_time_days": lead, "stock_days": stock_days, "target_days": lead + stock_days if lead is not None and lead > 0 else None, "target_end_date": deadline.isoformat() if deadline else None, "inventory_units": inventory.available_units if inventory else None, "sales_start_date": start.isoformat(), "sales_end_date": end.isoformat(), "sales_items": sales_items, "recorded_days": len(observed), "missing_days": missing_days, "stockout_days": stockout_days, "valid_days": days, "total_sold_units": units, "average_daily_units_raw": fraction_text(average) if average is not None else None, "average_daily_units_display": ceil_fraction(average) if average is not None else None, "average_daily_units_display_2dp": average_two_decimals(average) if average is not None else None, "coverage_days_raw": None, "coverage_days_display_units": None, "coverage_days_display": None, "target_units_raw": None, "calculation": None, "risk_evidence": None, "risk": "需人工核查", "recommendation_units": None, "warnings": notices, "review_status": "待处理", "latest_review": None, "review_history": []}  # 先建立不可计算的安全默认值。
    if blockers:  # 阻断时保留原始证据但不输出数量。
        return result, None  # 排序时不可计算项由风险顺序优先。
    if units == 0:  # 数据完整但没有需求信号。
        result["risk"] = "均值参考性弱"  # 无销量时不给出确定参考量。
        result["warnings"].append(warning("ZERO_SALES", "有效日总销量为零，无法给出确定建议量"))  # 不显示无限覆盖。
        return result, None  # 无数量和覆盖分数。
    coverage = Fraction(inventory.available_units * days, units)  # C=I/(U/D)。
    target = Fraction(units * (lead + stock_days), days)  # 目标期包含交期和到货后的备货天数。
    deficit = target - inventory.available_units  # 当前库存抵扣完整目标水位。
    evidence = project_lead_time_risk(end, inventory.available_units, units, days, lead)  # 生成交期内逐日余额证据。
    result["coverage_days_raw"] = fraction_text(coverage)  # 返回原始精度供详情复算。
    result["coverage_days_display_units"] = coverage.numerator // coverage.denominator  # 列表只向下取整展示。
    result["coverage_days_display"] = "少于 1 天" if coverage < 1 else f"约 {coverage.numerator // coverage.denominator} 天"  # 小于一天单独说明。
    result["target_units_raw"] = fraction_text(target)  # 暴露交期与备货期合计的目标水位。
    result["calculation"] = f"max(0, ceil({fraction_text(target)} - {inventory.available_units}))"  # 给详情可核对公式。
    result["recommendation_units"] = max(0, ceil_fraction(deficit))  # 任何可计算批次都给参考量。
    result["risk_evidence"] = evidence  # 到货前风险证据独立于补货目标水位。
    result["risk"] = "存在断货风险" if coverage < lead else "库存偏紧" if coverage <= lead + 1 and coverage < lead + stock_days else "库存充足" if coverage >= lead + stock_days else "需要补货"  # 按未取整覆盖天数判定现行风险。
    if evidence["first_negative_date"] is not None:  # 现货在交期内出现负余额。
        result["warnings"].append(warning("LEAD_TIME_SHORTAGE", f"{evidence['first_negative_date']} 交期内余额 {evidence['first_negative_balance_raw']} 件，可能在补货到达前缺货"))  # 不暗示已经下单。
    elif evidence["first_nonpositive_date"] is not None:  # 交期末零余额仍提示当日空窗。
        result["warnings"].append(warning("TARGET_DAY_STOCKOUT", f"{evidence['first_nonpositive_date']} 交期目标日余额为 0 件，可能存在当日缺货空窗"))  # 说明等号边界。
    return result, coverage  # 同组排序使用原始覆盖分数。


def load_decisions(db: Session, batch: ImportBatch, skus: list[SKU], stock_days: int = DEFAULT_STOCK_DAYS) -> list[tuple[dict, Fraction | None]]:  # 批量查询列表或详情所需数据。
    if batch.rule_version != "5":
        raise ValueError("旧版补货批次已停用，请导入现行规则数据")
    if not skus:
        return []  # 空页不执行无意义查询。
    codes = [sku.sku_code for sku in skus]  # 限定当前批次选中的 SKU。
    suppliers = {row.supplier_code: row for row in db.scalars(select(Supplier).where(Supplier.batch_id == batch.id)).all()}  # 不跨批次读取交期。
    inventories = {row.sku_code: row for row in db.scalars(select(Inventory).where(Inventory.batch_id == batch.id, Inventory.sku_code.in_(codes))).all()}  # 缺行保持真正缺失。
    sales = defaultdict(list)  # 按 SKU 汇总逐日销售。
    for row in db.scalars(select(DailySale).where(DailySale.batch_id == batch.id, DailySale.sku_code.in_(codes))).all():
        sales[row.sku_code].append(row)  # 原始缺行留给计算函数解释。
    reviews = defaultdict(list)  # 按批次和 SKU 隔离复核历史。
    for row in db.scalars(select(Review).where(Review.batch_id == batch.id, Review.sku_code.in_(codes)).order_by(Review.created_at.desc(), Review.id.desc())).all():
        reviews[row.sku_code].append(review_data(row))  # 最新记录排在最前。
    decisions = [calculate_decision(batch, sku, sales[sku.sku_code], inventories.get(sku.sku_code), suppliers.get(sku.supplier_code), stock_days) for sku in skus]  # 统一计算入口。
    for (result, _), sku in zip(decisions, skus):
        history = reviews[sku.sku_code]  # 只附加目标 SKU 的历史。
        result["review_history"] = history  # 详情展示完整追加记录。
        result["latest_review"] = history[0] if history else None  # 没有记录保持空值。
        if history:
            result["review_status"] = {"confirm": "已确认", "adjust": "已调整", "needs_data": "待补数据"}[history[0]["action"]]  # 复核状态独立于风险。
    return decisions  # 返回响应和原始覆盖分数。
