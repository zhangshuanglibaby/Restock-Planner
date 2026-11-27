"""建立独立于运营会话的工程评测运行和用例表。"""  # 保留可比较的历史快照。
from alembic import op  # 使用当前迁移事务的连接。
from app.db import Base  # 复用经过 ORM 定义的数据库约束。
from app import models  # 注册评测实体到元数据。
revision = "0007_evaluations"  # 标记本次迁移版本。
down_revision = "0006_chat_history"  # 在已有诊断记录之后建立关联。
branch_labels = None  # 不分出迁移分支。
depends_on = None  # 不增加跨分支依赖。
def upgrade() -> None:  # 先建立运行再建立关联的用例。
    Base.metadata.tables["evaluation_runs"].create(op.get_bind(), checkfirst=False)  # 创建运行及分页索引。
    Base.metadata.tables["evaluation_cases"].create(op.get_bind(), checkfirst=False)  # 创建逐例结果与诊断外键。
def downgrade() -> None:  # 仅撤销本任务新增的两张表。
    Base.metadata.tables["evaluation_cases"].drop(op.get_bind())  # 先删除依赖运行的用例。
    Base.metadata.tables["evaluation_runs"].drop(op.get_bind())  # 再删除运行记录。
