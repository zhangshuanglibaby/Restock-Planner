"""为 v3 供应商计划增加可空锚点和周期，并让安全天数只属于旧批次。"""
from alembic import op  # 使用迁移事务操作当前数据库。
import sqlalchemy as sa  # 定义新增字段与约束。
from sqlalchemy import inspect  # 兼容旧迁移从当前 ORM create_all 的建库方式。

revision = "0010_supplier_plan"  # 承接 SKU 开售日期迁移。
down_revision = "0009_sku_start_sale_date"  # 保持单一迁移链。
branch_labels = None  # 不建立并行分支。
depends_on = None  # 无额外迁移依赖。


def upgrade() -> None:  # 保留历史批次原值，仅让新版写入 NULL。
    connection = op.get_bind()  # 共用当前迁移事务的连接。
    supplier_columns = {column["name"] for column in inspect(connection).get_columns("suppliers")}  # 旧版可能已从现行元数据建表。
    if "plan_start_date" not in supplier_columns:  # 已有字段不重复增加。
        op.add_column("suppliers", sa.Column("plan_start_date", sa.Date(), nullable=True))  # 旧供应商保持 NULL。
    if "order_cycle_days" not in supplier_columns:  # 已有字段不重复增加。
        op.add_column("suppliers", sa.Column("order_cycle_days", sa.Integer(), nullable=True))  # 旧供应商保持 NULL。
    columns = {column["name"]: column for column in inspect(connection).get_columns("import_batches")}  # 检查旧的非空约束。
    if "safety_days" in columns and not columns["safety_days"]["nullable"]:  # 从现行 ORM 建表的空库可能没有历史字段。
        op.alter_column("import_batches", "safety_days", existing_type=sa.Integer(), nullable=True)  # 保留旧字段原值并允许新记录为空。
    checks = inspect(connection).get_check_constraints("suppliers")  # 旧迁移也可能已根据现行元数据创建未命名周期约束。
    if not any("order_cycle_days" in (constraint.get("sqltext") or "") for constraint in checks):  # 已有等效约束时不重复创建。
        op.create_check_constraint("ck_suppliers_order_cycle_days_positive", "suppliers", "order_cycle_days IS NULL OR order_cycle_days > 0")  # 维护正整数周期。


def downgrade() -> None:  # 禁止悄悄丢弃已有 v3 数据。
    connection = op.get_bind()  # 检查是否存在无法降级的批次。
    if connection.scalar(sa.text("SELECT count(*) FROM import_batches WHERE safety_days IS NULL")):  # v3 无法恢复旧非空语义。
        raise RuntimeError("存在新版批次，无法降级安全天数列")  # 明确要求先处理新记录。
    checks = inspect(connection).get_check_constraints("suppliers")  # 找到本迁移或当前 ORM 创建的周期约束。
    for constraint in checks:  # 降级必须先移除引用将被删除列的约束。
        if "order_cycle_days" in (constraint.get("sqltext") or ""):  # 不影响历史交期约束。
            op.drop_constraint(constraint["name"], "suppliers", type_="check")  # PostgreSQL 返回实际约束名。
    if inspect(connection).get_columns("import_batches"):  # 历史安全天数仍可恢复非空。
        op.alter_column("import_batches", "safety_days", existing_type=sa.Integer(), nullable=False)  # 恢复旧版字段要求。
    supplier_columns = {column["name"] for column in inspect(connection).get_columns("suppliers")}  # 检查需移除的字段。
    if "order_cycle_days" in supplier_columns:  # 回退周期字段。
        op.drop_column("suppliers", "order_cycle_days")  # 移除新版周期。
    if "plan_start_date" in supplier_columns:  # 回退锚点字段。
        op.drop_column("suppliers", "plan_start_date")  # 移除新版日期。
