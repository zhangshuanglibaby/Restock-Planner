"""新增人工复核追加式历史表。"""  # 此迁移不更改库存及在途结构。
from alembic import op  # 使用当前数据库迁移事务。
from app.db import Base  # 与运行时 ORM 共用表定义。
from app import models  # 注册复核模型到元数据。


revision = "0003_reviews"  # 标识本次迁移版本。
down_revision = "0002_import_batches"  # 依赖 SKU 和用户表已经建立。
branch_labels = None  # 不创建迁移分支。
depends_on = None  # 无其他迁移依赖。


def upgrade() -> None:  # 增加复核持久化表。
    Base.metadata.tables["reviews"].create(op.get_bind(), checkfirst=False)  # 从 ORM 定义创建同批次外键和唯一键。


def downgrade() -> None:  # 只回滚此迁移的表。
    Base.metadata.tables["reviews"].drop(op.get_bind())  # 不触及导入批次及基础认证数据。
