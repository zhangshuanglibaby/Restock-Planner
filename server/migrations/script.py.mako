"""${message}"""  # 说明新迁移的目标。
from alembic import op  # 使用 Alembic 的数据库操作接口。
import sqlalchemy as sa  # 定义迁移需要的 SQL 类型。
# 当前升级和回退步骤为占位，禁止直接执行未实现的迁移。


revision = ${repr(up_revision)}  # 本次迁移的唯一版本号。
down_revision = ${repr(down_revision)}  # 前置迁移版本号。
branch_labels = ${repr(branch_labels)}  # 可选迁移分支标签。
depends_on = ${repr(depends_on)}  # 可选跨分支依赖。


def upgrade() -> None:  # 将数据库升级到该版本。
    raise NotImplementedError("请先实现升级操作")  # 阻止执行尚未填充的迁移。


def downgrade() -> None:  # 回退该版本的数据库变更。
    raise NotImplementedError("请先实现回退操作")  # 阻止执行尚未填充的回退。
