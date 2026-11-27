"""新增批次导入与业务快照表。"""  # 说明迁移的业务边界。
from alembic import op  # 取得当前事务中的迁移连接。
from app.db import Base  # 复用模型中定义的字段及复合约束。
from app import models  # 确保所有业务表已经注册到元数据。


revision = "0002_import_batches"  # 指定批次迁移版本。
down_revision = "0001_auth"  # 首先完成账号表迁移。
branch_labels = None  # 不创建独立迁移分支。
depends_on = None  # 没有跨分支依赖。
TABLES = ("import_batches", "current_batch", "suppliers", "skus", "daily_sales", "inventory", "in_transit")  # 依照外键依赖顺序创建表。


def upgrade() -> None:  # 在一个迁移事务中建立完整批次表。
    Base.metadata.create_all(op.get_bind(), tables=[Base.metadata.tables[name] for name in TABLES], checkfirst=False)  # 用同一份 ORM 定义生成表和唯一约束。


def downgrade() -> None:  # 逆序删除本次引入的表。
    for name in reversed(TABLES):  # 首先删除依赖 SKU 的记录表。
        Base.metadata.tables[name].drop(op.get_bind())  # 保留之前迁移的认证数据表。
