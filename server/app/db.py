from collections.abc import Generator  # 标注数据库会话的生命周期。
from sqlalchemy import create_engine  # 创建共享数据库连接池。
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker  # 提供 ORM 2.0 基类与会话。
from app.config import get_settings  # 从环境读取数据库地址。


class Base(DeclarativeBase):  # 后续 ORM 模型统一继承该元数据基类。
    pass  # 表结构由具体模型和 Alembic 迁移定义。


engine = create_engine(get_settings().database_url, pool_pre_ping=True)  # 对过期连接进行连接前探测。
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)  # 每个请求使用独立会话。


def get_db() -> Generator[Session, None, None]:  # 依赖注入时获取并自动关闭连接。
    with SessionLocal() as session:  # 请求结束时释放数据库会话。
        yield session  # 将当前请求的会话交给路由。
