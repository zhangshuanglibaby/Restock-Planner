from datetime import datetime, timedelta, timezone  # 计算服务端会话撤销的截止时间。
from secrets import token_urlsafe  # 创建不可预测的会话及 CSRF 随机值。
from fastapi import Depends, HTTPException, Request  # 实现请求身份依赖。
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer  # 签发和校验限时签名。
from pwdlib import PasswordHash  # 使用 Argon2 对密码进行哈希与验证。
from sqlalchemy.orm import Session  # 标注 ORM 会话类型。
from app.config import get_settings  # 获取签名密钥及过期时间。
from app.db import get_db  # 获取独立的请求会话。
from app.models import RevokedSession, User  # 查询用户和服务端会话撤销记录。


password_hasher = PasswordHash.recommended()  # 使用库推荐的 Argon2 参数。
DUMMY_HASH = password_hasher.hash("invalid-account-placeholder")  # 对不存在账号执行等量哈希验证。
COOKIE_NAME = "session"  # 固定会话 cookie 名称。


def serializer() -> URLSafeTimedSerializer:  # 用单独的用途盐隔离会话签名。
    return URLSafeTimedSerializer(get_settings().session_secret, salt="session-v1")  # 防止其他签名用途混用。


def issue_session(user: User) -> tuple[str, str]:  # 同时生成会话票据及请求防伪值。
    csrf = token_urlsafe(32)  # 为每次登录生成新的随机令牌。
    token = serializer().dumps({"user_id": user.id, "csrf": csrf, "session_id": token_urlsafe(32)})  # 签名绑定身份、防伪值和会话标识。
    return token, csrf  # 客户端仅从登录或 me 响应读取 CSRF 值。


def read_session_token(token: str | None) -> dict | None:  # 让 HTTP 和本地 MCP 共用完全相同的会话验证规则。
    if not token:  # 匿名请求不具有会话。
        return None  # 不接受缺失的票据。
    try:  # 防止签名伪造及会话过期被视为有效。
        payload = serializer().loads(token, max_age=get_settings().session_seconds)  # 验证签名和生存时间。
    except (BadSignature, SignatureExpired):  # 损坏或过期签名统一按未登录处理。
        return None  # 不暴露签名失败细节。
    if not isinstance(payload, dict) or type(payload.get("user_id")) is not int or not isinstance(payload.get("csrf"), str) or not isinstance(payload.get("session_id"), str):  # 验证负载形状。
        return None  # 不接受旧版或无效的会话结构。
    return payload  # 返回校验后的身份信息。


def read_session(request: Request) -> dict | None:  # 从 HttpOnly cookie 读取可信负载。
    return read_session_token(request.cookies.get(COOKIE_NAME))  # HTTP 与本地客户端共享验签入口。


def session_user(db: Session, payload: dict | None) -> User | None:  # 每次请求重新确认账号及会话状态。
    if payload is None:  # 缺失或无效票据没有对应用户。
        return None  # 不访问业务表。
    user = db.get(User, payload["user_id"])  # 读取当前数据库中的账号状态。
    if user is None or not user.is_active or db.get(RevokedSession, payload["session_id"]) is not None:  # 账号停用和已退出票据都不能访问。
        return None  # 不暴露具体拒绝原因。
    return user  # 返回当前有效的主体。


def revoke_session(db: Session, payload: dict) -> None:  # 将退出的票据立即作废。
    db.add(RevokedSession(session_id=payload["session_id"], user_id=payload["user_id"], expires_at=datetime.now(timezone.utc) + timedelta(seconds=get_settings().session_seconds)))  # 保存最迟到期时间。
    db.commit()  # 持久化撤销，使旧 cookie 跨进程也无效。


def require_user(request: Request, db: Session = Depends(get_db)) -> User:  # 每次请求重新确认账号状态。
    user = session_user(db, read_session(request))  # 与本地 MCP 共用账号停用及退出撤销检查。
    if user is None:  # 缺少、过期或已撤销的会话不可访问业务接口。
        raise HTTPException(status_code=401, detail="请先登录")  # 避免泄漏账号状态。
    return user  # 把当前有效身份传给处理函数。
