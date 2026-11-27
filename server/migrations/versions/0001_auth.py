"""建立 pgvector 扩展及基础账号、会话表。"""  # 解释首个迁移的目标。
from alembic import op  # 使用迁移工具操作 PostgreSQL。
import sqlalchemy as sa  # 声明字段和数据库约束。


revision = "0001_auth"  # 标识本次迁移版本。
down_revision = None  # 首个版本没有前置迁移。
branch_labels = None  # 不使用迁移分支。
depends_on = None  # 不依赖其他迁移。


def upgrade() -> None:  # 升级到可用的认证基础表。
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")  # 启用 pgvector 供后续业务索引使用。
    op.create_table("users",  # 建立演示账户所在的数据表。
        sa.Column("id", sa.Integer(), primary_key=True),  # 用户内部主键。
        sa.Column("username", sa.String(length=100), nullable=False, unique=True),  # 唯一登录名。
        sa.Column("password_hash", sa.String(length=255), nullable=False),  # 仅保存 Argon2 哈希。
        sa.Column("role", sa.String(length=32), nullable=False),  # 保留未来角色扩展位。
        sa.Column("is_active", sa.Boolean(), nullable=False),  # 支持停用账号。
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),  # 保存建号时间。
    )  # 结束用户表定义。
    op.create_table("revoked_sessions",  # 建立退出后服务端撤销记录表。
        sa.Column("session_id", sa.String(length=80), primary_key=True),  # 存储随机票据 ID 而非签名 cookie。
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),  # 关联对应用户。
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),  # 标记可清理时间。
    )  # 结束撤销记录表定义。


def downgrade() -> None:  # 回退本任务创建的数据库表。
    op.drop_table("revoked_sessions")  # 先删除引用用户的会话撤销表。
    op.drop_table("users")  # 再删除用户表。
    op.execute("DROP EXTENSION IF EXISTS vector")  # 清理本次迁移使用的向量扩展。
