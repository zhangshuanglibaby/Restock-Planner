"""新增资料原文登记、版本与索引状态表。"""  # 仅建立资料元数据，不生成向量或检索分片。
from alembic import op  # 使用数据库迁移事务。
from app.db import Base  # 与运行时模型共用表定义。
from app import models  # 注册资料 ORM 表到元数据。


revision = "0004_documents"  # 标识资料维护迁移版本。
down_revision = "0003_reviews"  # 在已有认证和复核表之后执行。
branch_labels = None  # 不创建额外迁移分支。
depends_on = None  # 不依赖外部索引服务。


def upgrade() -> None:  # 新增资料持久化表。
    Base.metadata.tables["documents"].create(op.get_bind(), checkfirst=False)  # 与运行时模型一致的版本及状态约束。


def downgrade() -> None:  # 回滚本次表结构。
    Base.metadata.tables["documents"].drop(op.get_bind())  # 不修改先前的业务批次和复核表。
