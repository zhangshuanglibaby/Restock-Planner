import os  # 构造无密钥启动时的环境变量。
import subprocess  # 在全新进程中验证配置缺失会拒绝启动。
import sys  # 取得当前测试解释器的可执行路径。
from unittest.mock import patch  # 控制签名时间以验证会话过期。
from sqlalchemy import select  # 查询测试库中账号的密码哈希。
from sqlalchemy.orm import Session  # 创建隔离的查询会话。
from app.db import engine  # 访问已被夹具隔离的数据库。
from app.models import User  # 确认账号密码仅保存哈希。
from app.security import COOKIE_NAME, serializer  # 检查签名与会话过期行为。


ORIGIN = {"Origin": "http://localhost:8000"}  # 模拟可信本地浏览器来源。


def login(client):  # 通过公开接口建立一个真实会话。
    return client.post("/api/auth/login", headers=ORIGIN, json={"username": "admin", "password": "123456"})  # 使用本地演示凭据。


def test_login_me_logout_and_revoked_cookie(client):  # 覆盖完整的登录与退出流程。
    assert client.get("/api/protected").status_code == 401  # 未登录无法访问示例受保护资源。
    signed_in = login(client)  # 使用真实登录接口设置 cookie。
    assert signed_in.status_code == 200  # 正确凭据登录成功。
    assert signed_in.json()["data"]["username"] == "admin"  # 响应只提供安全身份信息。
    assert "password" not in str(signed_in.json())  # 接口不回显密码或哈希字段。
    assert "httponly" in signed_in.headers["set-cookie"].lower()  # 会话 cookie 禁止 JavaScript 读取。
    assert "samesite=lax" in signed_in.headers["set-cookie"].lower()  # cookie 限制跨站发送。
    old_cookie = client.cookies.get(COOKIE_NAME)  # 保存旧票据检查退出后重放。
    csrf = signed_in.json()["data"]["csrf_token"]  # 从响应获得防伪令牌。
    assert client.get("/api/auth/me").json()["data"]["csrf_token"] == csrf  # 页面刷新可恢复会话和 CSRF。
    assert client.get("/api/protected").status_code == 200  # 已登录能访问受保护资源。
    assert client.post("/api/auth/logout", headers={**ORIGIN, "X-CSRF-Token": csrf}).status_code == 200  # 退出时撤销票据。
    assert client.get("/api/auth/me").status_code == 401  # 浏览器 cookie 已清除。
    client.cookies.set(COOKIE_NAME, old_cookie)  # 模拟盗取旧签名票据后的重放。
    assert client.get("/api/protected").status_code == 401  # 服务端撤销使旧票据也无法访问。


def test_invalid_credentials_do_not_enumerate_and_are_hashed(client):  # 检查认证失败语义及数据库存储。
    wrong = client.post("/api/auth/login", headers=ORIGIN, json={"username": "admin", "password": "wrong"})  # 错误密码。
    missing = client.post("/api/auth/login", headers=ORIGIN, json={"username": "missing", "password": "wrong"})  # 不存在账号。
    assert wrong.status_code == missing.status_code == 401  # 两种失败统一返回 401。
    assert wrong.json()["error"] == missing.json()["error"]  # 不泄漏用户是否存在。
    with Session(engine) as db:  # 直接查看隔离测试数据库中的密码字段。
        account = db.scalar(select(User).where(User.username == "admin"))  # 查询演示账号记录。
        assert account.password_hash.startswith("$argon2")  # 确认使用 Argon2 保存哈希。
        assert account.password_hash != "123456"  # 数据库中没有明文演示密码。


def test_csrf_origin_and_error_shape(client):  # 检查写操作的来源和防伪限制。
    anonymous = client.post("/api/auth/logout", headers=ORIGIN)  # 匿名写请求。
    assert anonymous.status_code == 401  # 匿名请求受保护。
    assert anonymous.json()["request_id"] == anonymous.headers["x-request-id"]  # 错误含请求 ID。
    signed_in = login(client)  # 先登录以验证 CSRF 拦截。
    csrf = signed_in.json()["data"]["csrf_token"]  # 获取当前会话 CSRF 值。
    assert client.post("/api/auth/logout", headers=ORIGIN).status_code == 403  # 缺少令牌不能退出。
    assert client.post("/api/auth/logout", headers={**ORIGIN, "X-CSRF-Token": "wrong"}).json()["error"]["code"] == "CSRF_INVALID"  # 错误令牌被拒绝。
    assert client.post("/api/auth/logout", headers={"Origin": "https://untrusted.example", "X-CSRF-Token": csrf}).status_code == 403  # 跨站请求被拒绝。
    assert client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 403  # 缺失来源也不允许写入。
    assert client.get("/api/auth/me").status_code == 200  # 失败请求没有撤销会话。
    invalid = client.post("/api/auth/login", headers=ORIGIN, json={"username": "admin", "password": ""})  # 触发表单校验。
    assert invalid.status_code == 422  # 参数错误采用统一 422。
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"  # 提供稳定错误码。
    assert "123456" not in str(invalid.json())  # 错误不回显密码。


def test_expired_or_forged_cookie(client):  # 校验签名过期和伪造后的行为。
    signed_in = login(client)  # 获得合法令牌作为测试基础。
    cookie = next(cookie for cookie in client.cookies.jar if cookie.name == COOKIE_NAME)  # 保存登录响应实际设置的域和路径。
    payload = serializer().loads(cookie.value)  # 测试中解析真实会话内容。
    with patch("itsdangerous.timed.time.time", return_value=1):  # 模拟很久之前签发。
        expired = serializer().dumps(payload)  # 在过去时间戳签发票据。
    client.cookies.set(COOKIE_NAME, expired, domain=cookie.domain, path=cookie.path)  # 覆盖同一作用域的原票据而不新增同名 cookie。
    assert client.get("/api/auth/me").status_code == 401  # 过期会话无法恢复身份。
    client.cookies.set(COOKIE_NAME, "tampered", domain=cookie.domain, path=cookie.path)  # 在同一作用域替换成无效签名。
    assert client.get("/api/protected").status_code == 401  # 伪造签名无法访问资源。


def test_missing_secret_prevents_startup(client):  # 在子进程中证明不存在隐式默认密钥。
    environment = dict(os.environ)  # 复制当前独立测试环境。
    environment.pop("APP_SESSION_SECRET", None)  # 去掉唯一的签名密钥配置。
    result = subprocess.run([sys.executable, "-c", "from app.config import Settings; Settings.model_config['env_file'] = None; import app.main"], env=environment, capture_output=True, text=True, check=False)  # 禁用本地 .env 后实际导入应用，验证缺密钥时启动失败。
    assert result.returncode != 0  # 无签名密钥时必须启动失败。
    assert "session_secret" in result.stderr  # 明确指出缺少的配置。
    assert "password_hash" not in result.stderr  # 错误日志不暴露存储凭据。



def test_failed_logins_are_throttled(client):  # 连续失败登录受到基本节流保护。
    for attempt in range(5):  # 在一分钟窗口内连续失败五次。
        assert client.post("/api/auth/login", headers=ORIGIN, json={"username": "not-here", "password": "wrong"}).status_code == 401  # 失败统一提示。
    blocked = client.post("/api/auth/login", headers=ORIGIN, json={"username": "admin", "password": "123456"})  # 即使密码正确也先检查次数。
    assert blocked.status_code == 429  # 阻止进一步密码验证。
    assert "password" not in str(blocked.json())  # 节流错误不包含敏感字段。
