"""复核记录的输入校验、序列化与安全导出。"""  # 将复核边界集中管理，避免路由和详情各自定义状态。
import csv  # 使用标准库按 CSV 规则转义单元格。
import io  # 在内存中生成下载文件。
from datetime import datetime  # 表达按时间筛选的查询边界。
from typing import Literal  # 限定客户端允许提交的动作。
from pydantic import BaseModel, ConfigDict, Field  # 校验请求并拒绝伪造的建议字段。
from sqlalchemy import select  # 构建数据库参数化过滤条件。
from app.models import Review  # 复用持久化的追加式复核记录。


class ReviewInput(BaseModel):  # 明确限定人工复核可写的字段。
    model_config = ConfigDict(extra="forbid")  # 原系统建议量不能由客户端传入。
    action: Literal["confirm", "adjust", "needs_data"]  # 只有三种业务动作合法。
    stock_days: int | None = Field(default=None, ge=1, le=365, strict=True)  # 未提供时服务端默认七天。
    final_units: int | None = Field(default=None, ge=0, le=2147483647, strict=True)  # 仅接受数据库范围内的非负整数，不把布尔或小数当整数。
    reason: str | None = Field(default=None, max_length=2000)  # 修改原因和核查备注限制长度。


def review_data(row: Review) -> dict:  # 为列表、详情及提交返回同一份记录形状。
    return {"id": row.id, "batch_id": row.batch_id, "sku_code": row.sku_code, "action": row.action, "original_units": row.original_units, "final_units": row.final_units, "reason": row.reason, "operator_id": row.operator_id, "created_at": row.created_at.isoformat(), "rule_snapshot": row.rule_snapshot}  # 保留真实建议和规则快照。


def review_filter(batch_id: int | None, sku_code: str | None, start_at: datetime | None, end_at: datetime | None, action: str | None):  # 让分页与导出共享完全相同的筛选口径。
    query = select(Review)  # 从已保存的复核结果读取，不重新生成建议。
    if batch_id is not None:  # 明确指定批次时不能混入同名 SKU 的其他批次。
        query = query.where(Review.batch_id == batch_id)  # 在数据库侧按批次过滤。
    if sku_code is not None:  # SKU 编号采用精确匹配。
        query = query.where(Review.sku_code == sku_code)  # 不跨批次复用记录。
    if start_at is not None:  # 起点包含该时刻。
        query = query.where(Review.created_at >= start_at)  # 时间由数据库按时区比较。
    if end_at is not None:  # 终点包含该时刻。
        query = query.where(Review.created_at <= end_at)  # 导出与列表共享闭区间。
    if action is not None:  # 只过滤已验证的动作枚举。
        query = query.where(Review.action == action)  # 允许分别导出确认和调整记录。
    return query  # 调用者可追加排序及分页。


def safe_cell(value: object) -> object:  # CSV 输出前保护用户可控文本单元格。
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):  # 空格及控制空白前导也可能被表格软件忽略。
        return "'" + value  # 前置单引号强制按文本解释，并保留原始内容。
    return value  # 数值和普通文本保持原值。


def export_csv(rows: list[Review]) -> str:  # 导出的是复核结果而非采购单。
    output = io.StringIO(newline="")  # 避免平台自动转换换行造成空行。
    writer = csv.writer(output)  # 对逗号、引号和换行做标准 CSV 编码。
    writer.writerow(("批次ID", "SKU", "动作", "原建议量", "最终量", "原因/备注", "操作者ID", "复核时间"))  # 写入表格含义明确的固定表头。
    for row in rows:  # 导出当前筛选结果中的全部历史记录。
        writer.writerow(tuple(safe_cell(value) for value in (row.batch_id, row.sku_code, row.action, row.original_units, row.final_units, row.reason or "", row.operator_id, row.created_at.isoformat())))  # 空建议与空最终量仍保持空单元格。
    return "﻿" + output.getvalue()  # UTF-8 BOM 使常见中文表格软件正确识别编码。
