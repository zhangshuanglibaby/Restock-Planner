import os  # 从环境获取独立测试库地址。
from uuid import uuid4  # 给每次测试运行创建唯一数据库 schema。
import pytest  # 提供测试夹具与测试收集。
from fastapi.testclient import TestClient  # 通过真实 FastAPI 接口发送请求。
from sqlalchemy import create_engine, event, text  # 创建隔离测试数据库并配置连接。
from sqlalchemy.engine import make_url  # 比较规范化后的数据库连接目标。


TEST_URL = os.environ.get("APP_TEST_DATABASE_URL", "")  # 测试数据库必须显式配置。
DEV_URL = os.environ.get("APP_DATABASE_URL", "")  # 对比运行库防止误清理真实数据。
if not TEST_URL or not DEV_URL or make_url(TEST_URL).set(drivername="postgresql", query={}) == make_url(DEV_URL).set(drivername="postgresql", query={}):  # 防止连接参数变化掩盖相同数据库。
    pytest.exit("必须配置与 APP_DATABASE_URL 不同的 APP_TEST_DATABASE_URL")  # 不允许触碰开发数据库。
os.environ["APP_DATABASE_URL"] = TEST_URL  # 测试收集前将应用绑定到独立测试库。


@pytest.fixture(scope="session", autouse=True)  # 在加载服务代码之前建立隔离测试 schema。
def test_database():  # 为当前 pytest 会话准备独立的测试表。
    from app.db import Base, engine  # 读取服务实际使用的 ORM 引擎和元数据。
    from app import models  # 注册用户和会话撤销表模型。
    from app.security import password_hasher  # 用真实算法生成演示账号哈希。
    from sqlalchemy.orm import Session  # 对测试库插入演示账号。
    assert engine.url.database == create_engine(TEST_URL).url.database  # 禁止服务意外连接到开发库。
    schema = "test_" + uuid4().hex  # 用随机 schema 隔离不同测试运行。
    admin_engine = create_engine(TEST_URL)  # 管理 schema 创建和销毁。
    with admin_engine.begin() as conn:  # 在独立测试库中核对 pgvector 扩展。
        assert conn.scalar(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))  # 迁移应先在测试库启用扩展。
    with admin_engine.begin() as conn:  # 原子创建当前测试 schema。
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))  # schema 名来自随机十六进制值。
    with engine.begin() as conn:  # 使用应用连接避免切换数据库配置。
        conn.execute(text(f'SET search_path TO "{schema}", public'))  # 隔离表且能访问 public 下的 pgvector 类型。
        Base.metadata.create_all(conn, checkfirst=False)  # 在隔离 schema 强制建表，不能误复用 public 中同名表。
    @event.listens_for(engine, "connect")  # 使连接池新连接都访问当前测试 schema。
    def set_test_schema(dbapi_connection, connection_record):  # 建立新连接后设置搜索路径。
        with dbapi_connection.cursor() as cursor:  # 使用驱动级游标设置 schema。
            cursor.execute(f'SET search_path TO "{schema}", public')  # 保留隔离表并使扩展类型可见。
    engine.dispose()  # 丢弃尚未设置搜索路径的老连接。
    with Session(engine) as session:  # 在隔离的 schema 中写入测试用户。
        session.add(models.User(username="admin", password_hash=password_hasher.hash("123456"), role="admin", is_active=True))  # 测试只持有哈希。
        session.commit()  # 提交账号供 HTTP 接口登录。
    yield  # 运行全部接口测试。
    engine.dispose()  # 先释放访问测试 schema 的连接。
    with admin_engine.begin() as conn:  # 仅删除本次运行创建的 schema。
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))  # 不触及开发库和其他测试运行。
    admin_engine.dispose()  # 清理测试管理连接。


@pytest.fixture  # 每个测试用例使用独立 cookie 容器。
def client(test_database, monkeypatch):  # 构建真正的 FastAPI TestClient。
    from app import main as main_module
    monkeypatch.setattr(main_module, "launch_build", lambda *args: None)  # 旧接口测试显式触发工作线程；新测试另行验证自动调度。
    from app.main import create_app  # 延迟导入以保证测试环境先准备好。
    with TestClient(create_app(), base_url="http://localhost:8000") as api:  # 使用与可信来源一致的测试 URL。
        yield api  # 提供当前测试的请求客户端。
