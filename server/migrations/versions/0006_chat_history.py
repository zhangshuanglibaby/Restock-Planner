"""新增按批次与 SKU 隔离的问答历史及 AI 调用诊断。"""  # 历史引用和模型诊断按请求保留独立快照。
from alembic import op  # 使用当前迁移事务的数据库连接。
from app.db import Base  # 与应用模型复用字段、复合外键和索引定义。
from app import models  # 注册会话消息和 AI 调用日志元数据。


revision = "0006_chat_history"  # 本次迁移的唯一版本标识。
down_revision = "0005_document_index"  # 依赖已建立的批次 SKU 和资料索引表。
branch_labels = None  # 不新增独立迁移分支。
depends_on = None  # 不设置额外的跨分支依赖。


def upgrade() -> None:  # 先创建被引用的调用日志，再创建问答消息。
    Base.metadata.tables["ai_runs"].create(op.get_bind(), checkfirst=False)  # 建立含 JSONB 轨迹、检索命中和分页索引的诊断表。
    Base.metadata.tables["chat_messages"].create(op.get_bind(), checkfirst=False)  # 建立按批次和 SKU 分页的引用快照消息表。


def downgrade() -> None:  # 按外键依赖顺序撤回本次新增的两张表。
    Base.metadata.tables["chat_messages"].drop(op.get_bind())  # 先移除引用请求日志的问答消息。
    Base.metadata.tables["ai_runs"].drop(op.get_bind())  # 再移除请求诊断日志，保留其他业务表。
