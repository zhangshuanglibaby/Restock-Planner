from alembic import context  # 读取 Alembic 当前迁移配置。
from sqlalchemy import engine_from_config, pool  # 创建迁移专用数据库引擎。
from app.config import get_settings  # 从环境读取真正的数据库连接地址。
from app.db import Base  # 取得 ORM 元数据供后续迁移比对。
from app import models  # 注册所有当前 ORM 模型到元数据。


config = context.config  # 取得 alembic.ini 中的迁移参数。
config.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))  # 避免 INI 插值误解析 URL 中的百分号。
target_metadata = Base.metadata  # 将模型结构交给自动迁移比对。


def run_migrations_offline() -> None:  # 离线模式生成 SQL 而不连接数据库。
    context.configure(url=get_settings().database_url, target_metadata=target_metadata, literal_binds=True)  # 使用真实环境配置。
    with context.begin_transaction():  # 将迁移操作包在事务中。
        context.run_migrations()  # 执行当前版本的变更。


def run_migrations_online() -> None:  # 在线模式直接迁移 PostgreSQL。
    engine = engine_from_config(config.get_section(config.config_ini_section), prefix="sqlalchemy.", poolclass=pool.NullPool)  # 创建短生命周期连接。
    with engine.connect() as connection:  # 连接已启动的数据库。
        context.configure(connection=connection, target_metadata=target_metadata)  # 将连接和模型元数据交给 Alembic。
        with context.begin_transaction():  # 在事务里执行版本迁移。
            context.run_migrations()  # 执行尚未应用的变更。
    engine.dispose()  # 迁移结束后释放连接。


if context.is_offline_mode():  # 根据 Alembic 执行模式选择分支。
    run_migrations_offline()  # 只生成离线 SQL。
else:  # 正常情况下连接本地 PostgreSQL。
    run_migrations_online()  # 完成真实的版本迁移。
