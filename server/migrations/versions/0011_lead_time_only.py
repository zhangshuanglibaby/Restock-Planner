"""历史迁移：清理旧批次采购排期字段；已有批次时保留原字段与数据。"""
from alembic import op  # 在迁移事务中修改现有表结构。
import sqlalchemy as sa  # 声明回退时恢复的列类型。
from sqlalchemy import inspect  # 按实际数据库结构安全清理旧约束。


revision = "0011_lead_time_only"  # 承接供应商计划字段迁移。
down_revision = "0010_supplier_plan"  # 保持迁移链单向连续。
branch_labels = None  # 不建立并行迁移分支。
depends_on = None  # 无额外迁移依赖。


def upgrade() -> None:  # 已有批次时保留旧字段和原值，旧规则在应用层停用。
    connection = op.get_bind()  # 后续检查与结构变更共用同一事务。
    if connection.scalar(sa.text("SELECT count(*) FROM import_batches")):
        return  # 不删历史数据或其规则输入，后续由用户自行清理。
    supplier_columns = {column["name"] for column in inspect(connection).get_columns("suppliers")}  # 兼容不同初始化路径。
    for constraint in inspect(connection).get_check_constraints("suppliers"):  # 删除引用旧周期列的检查约束。
        if "order_cycle_days" in (constraint.get("sqltext") or ""):  # 不影响交期正整数约束。
            op.drop_constraint(constraint["name"], "suppliers", type_="check")  # 先删约束才能安全删列。
    if "order_cycle_days" in supplier_columns:  # 已经简化的数据库不重复删除。
        op.drop_column("suppliers", "order_cycle_days")  # 空批次库不再维护采购排期周期。
    if "plan_start_date" in supplier_columns:  # 已经简化的数据库不重复删除。
        op.drop_column("suppliers", "plan_start_date")  # 空批次库不再维护采购排期锚点。
    batch_columns = {column["name"] for column in inspect(connection).get_columns("import_batches")}  # 检查旧安全天数字段。
    for constraint in inspect(connection).get_check_constraints("import_batches"):  # 清理引用安全天数的约束。
        if "safety_days" in (constraint.get("sqltext") or ""):  # 保留其他批次约束。
            op.drop_constraint(constraint["name"], "import_batches", type_="check")  # 避免删除列时被约束阻断。
    if "safety_days" in batch_columns:  # 空库若仍有历史列则清理。
        op.drop_column("import_batches", "safety_days")  # 空批次库不再保留旧安全天数列。


def downgrade() -> None:  # 回退仅恢复字段形状，不伪造已经删除的历史数据。
    connection = op.get_bind()  # 按当前结构避免重复添加字段。
    batch_columns = {column["name"] for column in inspect(connection).get_columns("import_batches")}  # 读取批次列。
    if "safety_days" not in batch_columns:  # 恢复旧迁移允许为空的字段语义。
        op.add_column("import_batches", sa.Column("safety_days", sa.Integer(), nullable=True))  # 历史值未知保持 NULL。
    supplier_columns = {column["name"] for column in inspect(connection).get_columns("suppliers")}  # 读取供应商列。
    if "plan_start_date" not in supplier_columns:  # 恢复旧计划锚点形状。
        op.add_column("suppliers", sa.Column("plan_start_date", sa.Date(), nullable=True))  # 无法还原的值保持 NULL。
    if "order_cycle_days" not in supplier_columns:  # 恢复旧周期形状。
        op.add_column("suppliers", sa.Column("order_cycle_days", sa.Integer(), nullable=True))  # 无法还原的值保持 NULL。
        op.create_check_constraint("ck_suppliers_order_cycle_days_positive", "suppliers", "order_cycle_days IS NULL OR order_cycle_days > 0")  # 恢复正数约束。
