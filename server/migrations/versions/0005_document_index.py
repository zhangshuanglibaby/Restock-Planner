"""建立可原子切换的资料向量分片与重建任务表。"""  # 候选分片不影响已经激活的旧索引。
from alembic import op  # 在迁移事务内创建或删除数据库表。
from app.db import Base  # 使用与运行代码相同的表定义。
from app import models  # 注册任务和分片 ORM 模型。


revision = "0005_document_index"  # 本次迁移的唯一标识。
down_revision = "0004_documents"  # 必须先有资料登记表。
branch_labels = None  # 不增加迁移分支。
depends_on = None  # 没有其他迁移依赖。


def upgrade() -> None:  # 新增分片和可查询任务。
    Base.metadata.tables["index_builds"].create(op.get_bind())  # 保存构建进度与脱敏错误。
    Base.metadata.tables["document_chunks"].create(op.get_bind())  # 在 pgvector 类型的列中存储真实向量。


def downgrade() -> None:  # 按外键依赖逆序移除本次表。
    Base.metadata.tables["document_chunks"].drop(op.get_bind())  # 先移除依赖资料表的分片。
    Base.metadata.tables["index_builds"].drop(op.get_bind())  # 再移除任务历史。
