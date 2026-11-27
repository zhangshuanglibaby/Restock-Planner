from collections import defaultdict, deque  # 在进程内保存短时登录失败次数。
import anyio  # 断连后的收尾写入在取消保护中执行。
import os  # 关闭受控资料目录的文件描述符。
from datetime import datetime, timezone  # 验证按时间查询复核历史的边界并记录资料编辑时间。
from hashlib import sha256  # 对幂等请求的内容生成稳定指纹。
import json  # 将请求字段按固定顺序编码为指纹输入。
from urllib.parse import urlsplit  # 校验完整 Origin 的协议及主机。
from secrets import compare_digest  # 恒定时间比较 CSRF 值。
from threading import Lock, Thread  # 防止并发修改节流记录。
from time import monotonic  # 使用单调时钟计算节流时间窗口。
from uuid import uuid4  # 为每次 HTTP 请求生成独立请求 ID。
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response, Query, Header, UploadFile, File, Form  # 构建路由、后台任务及分页输入。
from fastapi.exceptions import RequestValidationError  # 捕获请求格式错误。
from fastapi.responses import JSONResponse, Response, StreamingResponse  # 统一返回错误 JSON、CSV 或 SSE 流。
from pydantic import BaseModel, Field  # 定义登录输入的验证规则。
from sqlalchemy import select, func, text  # 用参数化查询查找账号、统计数据并保护并发切换。
from sqlalchemy.orm import Session  # 声明数据库请求会话。
from starlette.middleware.base import BaseHTTPMiddleware  # 在路由前处理来源和 CSRF。
from app.config import get_settings  # 应用创建前校验签名密钥。
from app.db import get_db, SessionLocal  # 注入数据库会话。
from app.models import User, ImportBatch, CurrentBatch, Supplier, SKU, DailySale, Inventory, Review, Document, IndexBuild  # 读取认证账号、批次、复核、资料与索引任务。
from app.documents import DocumentCreate, DocumentUpdate, MAX_MARKDOWN_BYTES, document_data, document_directory, read_markdown, save_document  # 共用受控原文读写及版本响应。
from app.search import VolcEmbeddings, VECTOR_DIMENSIONS, LOCK_ID, build_data, current_build, drain_builds, enqueue_build, retrieve, start_build  # 重建与检索只读取已激活分片。
from app.chat_model import VolcChat  # 问答专用的可注入火山引擎流式模型适配器。
from app.chat import reject_target_change, stream_chat  # 单轮只读工作流及目标越界校验。
from app.chat_history import router as chat_history_router  # 注册按批次 SKU 隔离的历史及管理员诊断接口。
from app.evaluations import router as evaluation_router  # 注册管理员手动评测和历史查询接口。
from app.chat_record import begin_chat, finish_chat  # 问答开始及终态使用独立事务持久化。
from app.import_csv import validate_upload  # 预检与正式导入共用完全相同的解析和校验。
from app.import_workbook import inspect_workbook_date, validate_workbook_upload, workbook_template  # XLSX 仅负责转换，业务校验走 CSV 入口。
from app.sku_decisions import DEFAULT_STOCK_DAYS, RISK_ORDER, load_decisions  # 列表和详情复用同一份精确计算规则。
from app.reviews import ReviewInput, export_csv, review_data, review_filter  # 复用输入验证、历史筛选和安全 CSV 输出。
from app.security import COOKIE_NAME, DUMMY_HASH, issue_session, password_hasher, read_session, require_user, revoke_session  # 复用认证逻辑。


class LoginInput(BaseModel):  # 只接收账号和密码两个登录字段。
    username: str = Field(min_length=1, max_length=100)  # 拒绝空账号或超长输入。
    password: str = Field(min_length=1, max_length=1024)  # 限制密码输入体积。


class CurrentBatchInput(BaseModel):  # 切换请求只接受已存在的批次编号。
    batch_id: int = Field(gt=0)  # 拒绝无效的非正编号。


class ChatInput(BaseModel):  # 问答请求不允许自行传入批次、SKU 或工具参数。
    question: str = Field(min_length=1, max_length=2000)  # 限定单轮问题长度并拒绝空字符串。


def user_data(user: User, csrf: str) -> dict:  # 登录和查询身份返回同一数据结构。
    return {"id": user.id, "username": user.username, "role": user.role, "csrf_token": csrf}  # 绝不返回密码哈希。


def success(request: Request, data: dict) -> dict:  # 统一封装成功的 API 响应。
    return {"data": data, "meta": {"request_id": request.state.request_id}}  # 便于与错误响应关联。


def problem(request: Request, status: int, code: str, message: str, details: list | None = None) -> JSONResponse:  # 统一封装 API 错误。
    body = {"error": {"code": code, "message": message}, "request_id": request.state.request_id}  # 不包含请求原文。
    if details is not None:  # 只在字段验证错误时返回字段位置。
        body["error"]["details"] = details  # 不回显输入的密码或其他敏感值。
    return JSONResponse(status_code=status, content=body)  # 保持 401/403/422 一致的响应形状。


def active_batch(batch: ImportBatch | None) -> ImportBatch:
    if batch is None:
        raise HTTPException(status_code=404, detail="批次不存在")
    if batch.rule_version != "5":
        raise HTTPException(status_code=409, detail="旧版补货批次已停用，请导入现行规则数据")
    return batch


def checked_review_filter(batch_id: int | None, sku_code: str | None, start_at: datetime | None, end_at: datetime | None, action: str | None):  # 集中校验列表和下载共享的筛选输入。
    if action is not None and action not in {"confirm", "adjust", "needs_data"}:  # 禁止未知动作值。
        raise HTTPException(status_code=422, detail="复核动作筛选值不合法")  # 不执行不明确的筛选。
    if any(value is not None and value.utcoffset() is None for value in (start_at, end_at)):  # 时间必须带明确时区以避免混淆。
        raise HTTPException(status_code=422, detail="时间筛选必须带时区")  # 不依赖服务器本地时区。
    if start_at is not None and end_at is not None and start_at > end_at:  # 拒绝反向时间范围。
        raise HTTPException(status_code=422, detail="开始时间不能晚于结束时间")  # 保持列表和导出一致。
    return review_filter(batch_id, sku_code, start_at, end_at, action)  # 构建安全的参数化查询。


def persist_import(request: Request, db: Session, operator_id: int, records: dict, summaries: dict, metadata: dict) -> dict:
    """Commit either upload format as a single batch and pointer transaction."""
    db.commit()  # 结束 require_user 开启的只读事务，准备独立导入事务。
    batch = ImportBatch(**{key: value for key, value in metadata.items() if key != "rule_version"}, rule_version="5", status="imported", imported_by=operator_id)  # 备货目标规则采用新版本，旧批次快照不混用。
    with db.begin():
        db.execute(text("SELECT pg_advisory_xact_lock(20261120)"))
        db.add(batch)
        db.flush()
        for filename, model in (("suppliers.csv", Supplier), ("skus.csv", SKU), ("daily_sales.csv", DailySale), ("inventory.csv", Inventory)):
            db.add_all(model(batch_id=batch.id, **entry) for entry in records[filename])
            db.flush()
        pointer = db.get(CurrentBatch, 1, with_for_update=True)
        if pointer is None:
            db.add(CurrentBatch(id=1, batch_id=batch.id))
        else:
            pointer.batch_id = batch.id
    return success(request, {"batch_id": batch.id, "current_batch_id": batch.id, "files": summaries})


class LoginThrottle:  # 使用进程内固定窗口控制连续失败登录。
    def __init__(self) -> None:  # 为每个应用实例创建独立计数器。
        self.failures: dict[str, deque[float]] = defaultdict(deque)  # 仅存储时间戳不存凭据。
        self.lock = Lock()  # 保护并发请求对窗口的修改。

    def blocked(self, key: str) -> bool:  # 在进行昂贵的密码比对前检查次数。
        with self.lock:  # 保证读取和淘汰是原子操作。
            now = monotonic()  # 获取不会因系统时间跳变而后退的时间。
            attempts = self.failures[key]  # 根据来源地址聚合失败次数。
            while attempts and now - attempts[0] > 60:  # 移除一分钟之前的失败。
                attempts.popleft()  # 释放过期的失败记录。
            return len(attempts) >= 5  # 一分钟内五次失败后拒绝。

    def record(self, key: str) -> None:  # 仅记录失败登录。
        with self.lock:  # 防止同时写入时丢失次数。
            self.failures[key].append(monotonic())  # 不记录账号、密码或请求体。

    def clear(self, key: str) -> None:  # 成功登录后清空该来源的失败记录。
        with self.lock:  # 保持并发访问安全。
            self.failures.pop(key, None)  # 下一次登录从新窗口开始。


def launch_build(provider: object, dimensions: int) -> None:
    # Starlette BackgroundTasks joins sync work before TestClient returns; a daemon
    # thread keeps the upload response independent of slow remote embeddings.
    Thread(target=drain_builds, args=(provider, dimensions), daemon=True, name="document-index").start()


class RequestGuard(BaseHTTPMiddleware):  # 对所有写接口施加统一的浏览器安全边界。
    async def dispatch(self, request: Request, call_next):  # 在请求进入路由前执行检查。
        request.state.request_id = uuid4().hex  # 生成不可由客户端冒充的请求 ID。
        if request.method not in {"GET", "HEAD", "OPTIONS"}:  # 写请求必须来自可信来源。
            origin = request.headers.get("origin")  # 浏览器写请求会提供 Origin。
            if origin not in get_settings().allowed_origins or urlsplit(origin).netloc != request.headers.get("host"):  # 只接受实际请求主机对应的可信同源请求。
                result = problem(request, 403, "FORBIDDEN_ORIGIN", "请求来源不受信任")  # 返回统一 403。
                result.headers["X-Request-ID"] = request.state.request_id  # 错误也提供请求追踪信息。
                return result  # 不访问后续路由或数据库。
            if request.url.path != "/api/auth/login":  # 登录前没有会话，因此登录不需要 CSRF。
                payload = read_session(request)  # 提前读取签名绑定的 CSRF 值。
                csrf = request.headers.get("X-CSRF-Token", "")  # 只接受显式请求头中的令牌。
                if payload is None:  # 匿名写请求首先归类为未登录。
                    result = problem(request, 401, "UNAUTHORIZED", "请先登录")  # 统一返回 401。
                    result.headers["X-Request-ID"] = request.state.request_id  # 在失败响应上保留请求 ID。
                    return result  # 阻止匿名写入。
                if not compare_digest(csrf, payload["csrf"]):  # CSRF 必须与当前会话绑定。
                    result = problem(request, 403, "CSRF_INVALID", "缺少或无效的防伪令牌")  # 返回统一 403。
                    result.headers["X-Request-ID"] = request.state.request_id  # 在失败响应上保留请求 ID。
                    return result  # 不执行目标写操作。
        result = await call_next(request)  # 放行合法请求并获得响应。
        result.headers["X-Request-ID"] = request.state.request_id  # 为全部响应附上请求 ID。
        return result  # 把响应交还客户端。


def create_app() -> FastAPI:  # 使用应用工厂隔离每轮接口测试。
    settings = get_settings()  # 缺失签名密钥时在应用创建阶段失败。
    app = FastAPI(title="补货工作台 API")  # 创建业务与工程诊断共用的服务应用。
    app.include_router(chat_history_router)  # 历史和诊断沿用全局鉴权及请求 ID 中间件。
    app.include_router(evaluation_router)  # 评测与诊断共享管理员授权和请求保护。
    app.state.login_throttle = LoginThrottle()  # 为当前服务实例设置最基本登录节流。
    app.state.embedding_provider = VolcEmbeddings(settings)  # 测试可替换的真实向量模型适配器。
    app.state.chat_model = VolcChat(settings)  # 测试可注入可控模型替身，真实配置缺失时报告不可用。
    app.add_middleware(RequestGuard)  # 在任何请求抵达路由前检查来源和防伪值。

    @app.on_event("startup")
    def resume_queued_builds() -> None:
        # Durable tasks survive a process restart; the database lock elects one worker.
        with SessionLocal() as session:
            queued = session.scalar(select(IndexBuild.id).where(IndexBuild.status.in_(("queued", "building"))).limit(1))
        if queued is not None:
            launch_build(app.state.embedding_provider, settings.embedding_dimensions)


    @app.exception_handler(HTTPException)  # 把业务 HTTP 异常转成统一错误结构。
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:  # 处理 401/403 等错误。
        code = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND"}.get(error.status_code, "HTTP_ERROR")  # 使用稳定错误码。
        return problem(request, error.status_code, code, str(error.detail))  # 不把异常或敏感上下文回显。

    @app.exception_handler(RequestValidationError)  # 把 Pydantic 校验失败转成统一结构。
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:  # 处理请求格式错误。
        details = [{"field": ".".join(str(part) for part in item["loc"]), "code": item["type"]} for item in error.errors()]  # 只输出位置和类型。
        return problem(request, 422, "VALIDATION_ERROR", "请求参数不合法", details)  # 不输出输入内容。

    @app.post("/api/auth/login")  # 提供唯一初始账号的登录入口。
    def login(body: LoginInput, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:  # 验证凭据并设置签名 cookie。
        key = request.client.host if request.client else "unknown"  # 按实际连接来源限制失败次数。
        if app.state.login_throttle.blocked(key):  # 达到失败阈值则暂时停止验证。
            raise HTTPException(status_code=429, detail="尝试过于频繁，请稍后重试")  # 不透露账号是否存在。
        user = db.scalar(select(User).where(User.username == body.username))  # 参数化查询避免注入。
        correct = password_hasher.verify(body.password, user.password_hash if user else DUMMY_HASH)  # 不存在账号也执行哈希校验。
        if user is None or not user.is_active or not correct:  # 将全部凭据失败合并处理。
            app.state.login_throttle.record(key)  # 将失败计入当前来源的节流窗口。
            raise HTTPException(status_code=401, detail="账号或密码错误")  # 不区分不存在与密码错误。
        app.state.login_throttle.clear(key)  # 正确登录后解除该来源的短时限制。
        token, csrf = issue_session(user)  # 签发当前登录独有的会话和 CSRF 值。
        response.set_cookie(COOKIE_NAME, token, max_age=settings.session_seconds, httponly=True, samesite="lax", secure=False, path="/")  # 本地 HTTP 使用 HttpOnly/Lax 限时 cookie。
        return success(request, user_data(user, csrf))  # 返回身份及用于写接口的令牌。

    @app.get("/api/auth/me")  # 提供刷新页面后的会话恢复。
    def me(request: Request, user: User = Depends(require_user)) -> dict:  # 仅允许有效会话查询身份。
        return success(request, user_data(user, read_session(request)["csrf"]))  # 将当前会话的 CSRF 值重新交给前端。

    @app.post("/api/auth/logout")  # 提供登录后退出入口。
    def logout(request: Request, response: Response, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 作废当前会话。
        revoke_session(db, read_session(request))  # 持久化撤销旧票据防止重放。
        response.delete_cookie(COOKIE_NAME, path="/")  # 清除浏览器持有的 cookie。
        return success(request, {"logged_out": True})  # 告知客户端退出已经完成。

    @app.get("/api/protected")  # 提供后续受保护接口可复用的鉴权示例。
    def protected(request: Request, user: User = Depends(require_user)) -> dict:  # 匿名请求由依赖拦截。
        return success(request, {"username": user.username})  # 只返回可公开的账号名。

    @app.get("/api/import-batches/workbook/template")  # 下载与服务端四份 CSV 完全一致的工作簿模板。
    def download_workbook_template(user: User = Depends(require_user)) -> Response:
        return Response(content=workbook_template(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": 'attachment; filename="import-template.xlsx"'})

    @app.post("/api/import-batches/workbook/inspect")  # 选择工作簿时读取显式库存快照日期，不写库。
    async def inspect_workbook_batch(request: Request, user: User = Depends(require_user)) -> dict:
        as_of_date, issues = await inspect_workbook_date(request)
        return success(request, {"as_of_date": as_of_date, "issues": issues})

    @app.post("/api/import-batches/workbook/validate")  # XLSX 预检不修改任何业务数据。
    async def validate_workbook_batch(request: Request, user: User = Depends(require_user)) -> dict:
        records, summaries, problems, metadata = await validate_workbook_upload(request)
        return success(request, {"valid": not problems, "files": summaries, "issues": problems})

    @app.post("/api/import-batches/workbook", response_model=None)  # 工作簿导入与四 CSV 共用事务写入。
    async def import_workbook_batch(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict | JSONResponse:
        records, summaries, problems, metadata = await validate_workbook_upload(request)
        if problems:
            return problem(request, 422, "IMPORT_INVALID", "工作簿校验失败，未导入批次", problems)
        return persist_import(request, db, user.id, records, summaries, metadata)

    @app.post("/api/import-batches/validate")  # 在预检阶段不进行任何数据库写入。
    async def validate_batch(request: Request, user: User = Depends(require_user)) -> dict:  # 登录用户提交完整 multipart 表单。
        records, summaries, problems, metadata = await validate_upload(request)  # 解析四份文件并核对跨文件关联。
        return success(request, {"valid": not problems, "files": summaries, "issues": problems})  # 即使无效也提供全部可定位问题。

    @app.post("/api/import-batches", response_model=None)  # 正式导入必须重新读取本次上传的全部文件。
    async def import_batch(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict | JSONResponse:  # 将整个批次写入同一事务。
        records, summaries, problems, metadata = await validate_upload(request)  # 不信任任何上次预检的结果。
        if problems:  # 任意阻断问题都不接触业务表。
            return problem(request, 422, "IMPORT_INVALID", "CSV 校验失败，未导入批次", problems)  # 保留逐文件逐行定位。
        return persist_import(request, db, user.id, records, summaries, metadata)

    @app.get("/api/import-batches")  # 查询当前指针及可翻页的历史批次。
    def list_batches(request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 限制每页最多一百条。
        current = db.get(CurrentBatch, 1)  # 读取唯一当前批次指针。
        total = db.scalar(select(func.count()).select_from(ImportBatch).where(ImportBatch.rule_version == "5"))  # 停用的旧批次不进入运营列表。
        batches = db.scalars(select(ImportBatch).where(ImportBatch.rule_version == "5").order_by(ImportBatch.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()  # 仅显示现行批次。
        current_id = current.batch_id if current and db.scalar(select(ImportBatch.id).where(ImportBatch.id == current.batch_id, ImportBatch.rule_version == "5")) else None
        items = []  # 为每条批次记录附带原始记录数。
        for batch in batches:  # 查询当页批次的四份文件统计。
            counts = {filename: db.scalar(select(func.count()).select_from(model).where(model.batch_id == batch.id)) for filename, model in (("skus.csv", SKU), ("daily_sales.csv", DailySale), ("inventory.csv", Inventory), ("suppliers.csv", Supplier))}  # 计数只限该批次。
            items.append({"id": batch.id, "name": batch.name, "as_of_date": batch.as_of_date.isoformat(), "rule_version": batch.rule_version, "status": batch.status, "imported_at": batch.imported_at.isoformat(), "imported_by": batch.imported_by, "sku_count": counts["skus.csv"], "record_counts": counts, "is_current": current_id == batch.id})  # 返回完整批次概览。
        return {"data": {"items": items, "current_batch_id": current_id}, "meta": {"request_id": request.state.request_id, "page": page, "page_size": page_size, "total": total}}  # 统一分页元数据。

    @app.put("/api/import-batches/current")  # 仅允许人工选择现行规则批次。
    def switch_batch(body: CurrentBatchInput, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 在一个事务中更换唯一指针。
        db.commit()  # 结束身份检查时开启的只读事务。
        with db.begin():  # 任何失败都保持旧批次可用。
            db.execute(text("SELECT pg_advisory_xact_lock(20261120)"))  # 与导入共享事务锁，串行化全部指针写入。
            active_batch(db.get(ImportBatch, body.batch_id))  # 旧批次不可重新设为当前批次。
            pointer = db.get(CurrentBatch, 1, with_for_update=True)  # 对同一行加锁避免并发切换交错。
            if pointer is None:  # 理论上没有成功批次时才无指针。
                db.add(CurrentBatch(id=1, batch_id=body.batch_id))  # 保持单行指针约束。
            else:  # 覆盖旧指针而不修改历史记录。
                pointer.batch_id = body.batch_id  # 提交时原子切换。
        return success(request, {"current_batch_id": body.batch_id})  # 返回切换后的批次编号。

    @app.get("/api/batches/{batch_id}/skus")  # 查询指定历史批次的可筛选风险列表。
    def list_skus(request: Request, batch_id: int, q: str | None = Query(None, max_length=200), supplier: str | None = Query(None, max_length=80), risk: str | None = Query(None), review: str | None = Query(None), page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), sort: str = Query("risk"), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 认证、参数和分页都由框架验证。
        batch = active_batch(db.get(ImportBatch, batch_id) if batch_id > 0 else None)  # 只查询现行规则批次。
        if risk is not None and risk not in RISK_ORDER:  # 风险筛选只接受已定义状态。
            raise HTTPException(status_code=422, detail="风险筛选值不合法")  # 拒绝未知枚举。
        if review is not None and review not in {"待处理", "已确认", "已调整", "待补数据"}:  # 只允许 PRD 定义的复核状态筛选。
            raise HTTPException(status_code=422, detail="复核筛选值不合法")  # 尚无复核记录时非待处理状态自然返回空结果。
        if sort not in {"risk", "sku_code", "coverage_days", "recommendation_units"}:  # 字段名只能从白名单中选择。
            raise HTTPException(status_code=422, detail="排序字段不合法")  # 不把客户端输入当 SQL 表达式。
        statement = select(SKU).where(SKU.batch_id == batch.id)  # 先限制到目标批次。
        if q:  # 自由文本仅搜索当前 SKU 的身份字段。
            statement = statement.where((SKU.sku_code.contains(q, autoescape=True)) | (SKU.style_code.contains(q, autoescape=True)) | (SKU.style_name.contains(q, autoescape=True)) | (SKU.color.contains(q, autoescape=True)) | (SKU.size.contains(q, autoescape=True)))  # SQLAlchemy 参数化并转义通配符。
        if supplier:  # 使用供应商业务编号精确筛选。
            statement = statement.where(SKU.supplier_code == supplier)  # 不跨批次关联供应商。
        skus = db.scalars(statement.order_by(SKU.sku_code)).all()  # 先取筛选后的候选 SKU 供计算态排序。
        decisions = load_decisions(db, batch, skus)  # 风险/覆盖/建议都由同一服务计算。
        if risk is not None:  # 风险是计算结果而不是数据库原始列。
            decisions = [item for item in decisions if item[0]["risk"] == risk]  # 先筛选再统计总数。
        if review is not None:  # 复核状态与风险状态独立。
            decisions = [item for item in decisions if item[0]["review_status"] == review]  # 尚无复核记录时其他合法状态自然无匹配项。
        if sort == "risk":  # 默认先风险优先、同组按原始覆盖天数升序。
            decisions.sort(key=lambda item: (RISK_ORDER[item[0]["risk"]], item[1] is None, item[1] if item[1] is not None else 0, item[0]["sku_code"]))  # 稳定 SKU 编号打破并列。
        elif sort == "sku_code":  # 按 SKU 编号升序手动排序。
            decisions.sort(key=lambda item: item[0]["sku_code"])  # 使用业务编号稳定翻页。
        elif sort == "coverage_days":  # 按未取整的真实覆盖天数排序。
            decisions.sort(key=lambda item: (item[1] is None, item[1] if item[1] is not None else 0, item[0]["sku_code"]))  # 无法计算的值排在最后。
        else:  # 按确定的建议量从少到多排序。
            decisions.sort(key=lambda item: (item[0]["recommendation_units"] is None, item[0]["recommendation_units"] if item[0]["recommendation_units"] is not None else 0, item[0]["sku_code"]))  # null 与零件严格区分。
        total = len(decisions)  # 总数反映全部筛选条件而非本页大小。
        items = [item[0] for item in decisions[(page - 1) * page_size:page * page_size]]  # 排序完成后再分页。
        return {"data": {"batch_id": batch.id, "as_of_date": batch.as_of_date.isoformat(), "items": items}, "meta": {"request_id": request.state.request_id, "page": page, "page_size": page_size, "total": total}}  # 返回与批次列表一致的分页包装。

    @app.get("/api/batches/{batch_id}/skus/{sku_code}")  # 根据批次与业务编号获取单 SKU 可复核详情。
    def sku_detail(request: Request, batch_id: int, sku_code: str, stock_days: int | None = Query(None, ge=1, le=365), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 可选备货天数只改变本次试算。
        batch = active_batch(db.get(ImportBatch, batch_id) if batch_id > 0 else None)  # 仅允许现行规则批次。
        sku = db.scalar(select(SKU).where(SKU.batch_id == batch.id, SKU.sku_code == sku_code))  # 同批次业务键精确查询。
        if sku is None:  # 其他批次拥有同名 SKU 时同样返回不存在。
            raise HTTPException(status_code=404, detail="SKU 不存在于该批次")  # 不回退到当前批次。
        result = load_decisions(db, batch, [sku], stock_days if stock_days is not None else DEFAULT_STOCK_DAYS)[0][0]  # 按本次备货天数试算。
        return success(request, result)  # 详情以统一成功包装返回完整证据。

    @app.post("/api/batches/{batch_id}/skus/{sku_code}/chat/stream")  # 仅对 URL 指定对象提供登录保护的单轮 SSE 问答。
    def chat_stream(batch_id: int, sku_code: str, body: ChatInput, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> StreamingResponse:  # 来源及 CSRF 由全局中间件检查。
        batch = active_batch(db.get(ImportBatch, batch_id) if batch_id > 0 else None)  # 流开始前拒绝停用批次。
        sku = db.scalar(select(SKU).where(SKU.batch_id == batch_id, SKU.sku_code == sku_code))  # 用批次和 SKU 复合键检查目标。
        if sku is None:  # 同名 SKU 在别的批次不构成授权目标。
            raise HTTPException(status_code=404, detail="SKU 不存在于该批次")  # 不透露其他批次信息。
        if reject_target_change(body.question):  # 显式拒绝更改目标或写入业务记录的提示词。
            raise HTTPException(status_code=403, detail="问题不能改查其他对象或执行写操作")  # 无任何工具调用。
        request_id = request.state.request_id  # 流结束后也保留本次请求标识。
        user_id = user.id  # 释放鉴权会话前保留操作者主键。
        rule_version = batch.rule_version  # 初始版本来自实际目标批次。
        db.rollback()  # 不把鉴权查询的事务延长至外部模型响应结束。
        configured_model = settings.chat_model if isinstance(app.state.chat_model, VolcChat) else type(app.state.chat_model).__name__  # 替身与真实模型均记录可辨认的实际调用类型。
        started = begin_chat(batch_id, sku_code, user_id, request_id, body.question, configured_model, rule_version)  # 开始传输前原子记录问题和生成中状态。
        trace = {}  # 每条 SSE 流独有的工具和模型用量轨迹。
        async def generate():  # 异步迭代使客户端断连时取消信号能进入 finally。
            completed = False  # 只有真正发出 done 才视为成功。
            interrupted = True  # 未正常耗尽的迭代默认为客户端中断。
            source = stream_chat(batch_id, sku_code, body.question, request_id, app.state.embedding_provider, settings.embedding_dimensions, app.state.chat_model, trace)  # 图和模型使用同一轮独立轨迹。
            marker = object()  # 用唯一对象区分迭代完成与合法 SSE 文本。
            try:  # 网络断连会取消此异步生成器。
                while True:  # 在工作线程运行同步模型 I/O 而不阻塞事件循环。
                    chunk = await anyio.to_thread.run_sync(lambda: next(source, marker))  # 保持增量发送，不等待完整回答。
                    if chunk is marker:  # 只有正常结束才确认是否失败或完成。
                        interrupted = False  # SSE error 也属于正常耗尽而非客户端断开。
                        break  # 结束流并进入最终状态持久化。
                    if chunk.startswith("event: done\n"):  # 完成标识只由已验证的工作流发出。
                        completed = True  # 在发送最终事件前记录成功标识。
                    yield chunk  # 将真实 SSE 增量立即交给客户端。
            finally:  # 关闭、异常及取消均不能把不完整文本视为成功。
                with anyio.CancelScope(shield=True):  # 断连取消不应跳过数据库终态写入。
                    await anyio.to_thread.run_sync(source.close)  # 清理可能仍持有的模型流或图迭代器。
                    await anyio.to_thread.run_sync(finish_chat, request_id, trace, started, completed, interrupted)  # 保存完成、失败或中断与实际工具轨迹。
        return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})  # 保留既有 SSE 契约并持久化真实状态。

    @app.post("/api/batches/{batch_id}/skus/{sku_code}/reviews")  # 对指定批次 SKU 追加人工复核。
    def submit_review(batch_id: int, sku_code: str, body: ReviewInput, request: Request, idempotency_key: str = Header(min_length=1, max_length=128), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 仅当前已登录用户可提交。
        if not idempotency_key.strip():  # 空白键无法识别意外双击。
            raise HTTPException(status_code=422, detail="幂等键不能为空")  # 禁止无意义的去重键。
        active_batch(db.get(ImportBatch, batch_id) if batch_id > 0 else None)  # 幂等重试也不能读取已停用批次的旧记录。
        fingerprint = sha256(json.dumps({"batch_id": batch_id, "sku_code": sku_code, **body.model_dump()}, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()  # 将路径与完整输入都绑定到幂等请求。
        operator_id = user.id  # 在关闭认证读取事务之前保存主键。
        db.commit()  # 后续锁和写入使用一个独立事务。
        with db.begin():  # 锁、重算和插入在同一数据库事务完成。
            db.execute(text("SELECT pg_advisory_xact_lock(20261121)"))  # 串行化幂等检查与写入，避免并发双击。
            existing = db.scalar(select(Review).where(Review.operator_id == operator_id, Review.idempotency_key == idempotency_key))  # 重试优先获取第一次保存的结果。
            if existing is not None:  # 相同键重试不能再次追加。
                if existing.request_fingerprint != fingerprint:  # 不允许把相同键用于不同动作或目标。
                    raise HTTPException(status_code=409, detail="幂等键已用于另一项复核")  # 显式拒绝误复用。
                result = review_data(existing)  # 重试返回首次提交时的原始快照。
            else:  # 新的主动复核需要再次取得真实建议。
                batch = active_batch(db.get(ImportBatch, batch_id) if batch_id > 0 else None)  # 锁内再次确认批次仍可用。
                sku = db.scalar(select(SKU).where(SKU.batch_id == batch_id, SKU.sku_code == sku_code))  # 用复合业务键核对归属。
                if sku is None:  # 同名 SKU 在别的批次不代表当前目标存在。
                    raise HTTPException(status_code=404, detail="SKU 不存在于该批次")  # 阻止跨批次写入。
                decision = load_decisions(db, batch, [sku], body.stock_days if body.stock_days is not None else DEFAULT_STOCK_DAYS)[0][0]  # 服务端按本次备货天数重新计算建议。
                original = decision["recommendation_units"]  # 空值与零件是两种不同业务状态。
                reason = (body.reason or "").strip() or None  # 空白备注持久化为空值。
                if original is None:  # 真正数据不足时只允许留下待核查备注。
                    if body.action != "needs_data" or body.final_units is not None or not reason:  # 不接受无建议的确认或修改。
                        raise HTTPException(status_code=422, detail="无确定参考量时只能提交核查备注")  # 不伪造原建议或最终量。
                    final = None  # 待补数据没有确认数量。
                else:  # 有确定参考量时，提交动作必须与服务端原值对应。
                    if body.action == "confirm" and (body.final_units is None or body.final_units == original):  # 原样确认可省略数量或明确填相同量。
                        final = original  # 最终量始终以服务端重新计算值为准。
                    elif body.action == "adjust" and body.final_units is not None and body.final_units != original:  # 调整数值时备注选填。
                        final = body.final_units  # 非负整数已在请求模型层验证。
                    else:  # 错误动作或数量不能进入历史。
                        raise HTTPException(status_code=422, detail="确认须等于系统参考量；调整须提交不同的非负整数")  # 保持原值与最终量可审计。
                snapshot = {"rule_version": batch.rule_version, "as_of_date": batch.as_of_date.isoformat(), "lead_time_days": decision["lead_time_days"], "target_days": decision["target_days"], "target_end_date": decision["target_end_date"], "valid_days": decision["valid_days"], "total_sold_units": decision["total_sold_units"], "inventory_units": decision["inventory_units"], "recommendation_units": original, "stock_days": decision["stock_days"]}  # 固化现行规则的输入与建议。
                row = Review(batch_id=batch_id, sku_code=sku_code, action=body.action, original_units=original, final_units=final, reason=reason, operator_id=operator_id, idempotency_key=idempotency_key, request_fingerprint=fingerprint, rule_snapshot=snapshot)  # 每次新键生成独立审计记录。
                db.add(row)  # 只写复核表。
                db.flush()  # 在提交前取得数据库分配的主键。
                result = review_data(row)  # 响应包含当时的建议和决策证据。
        return success(request, result)  # 事务提交成功后才返回复核结果。

    @app.get("/api/reviews")  # 分页查询跨批次的历史复核。
    def list_reviews(request: Request, batch_id: int | None = Query(None, gt=0), sku_code: str | None = Query(None, max_length=80), start_at: datetime | None = Query(None), end_at: datetime | None = Query(None), action: str | None = Query(None), page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 所有查询都需要有效登录。
        if batch_id is not None:
            active_batch(db.get(ImportBatch, batch_id))  # 明确查询停用批次时不伪装成空记录。
        query = checked_review_filter(batch_id, sku_code, start_at, end_at, action).join(ImportBatch, Review.batch_id == ImportBatch.id).where(ImportBatch.rule_version == "5")  # 旧复核记录留在库内但不对运营开放。
        total = db.scalar(select(func.count()).select_from(query.subquery()))  # 分页总数不受页大小影响。
        rows = db.scalars(query.order_by(Review.created_at.desc(), Review.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()  # 最新复核先展示。
        return {"data": {"items": [review_data(row) for row in rows]}, "meta": {"request_id": request.state.request_id, "page": page, "page_size": page_size, "total": total}}  # 与既有接口保持分页结构。

    @app.get("/api/reviews/export")  # 下载筛选后的复核结果 CSV。
    def download_reviews(request: Request, batch_id: int | None = Query(None, gt=0), sku_code: str | None = Query(None, max_length=80), start_at: datetime | None = Query(None), end_at: datetime | None = Query(None), action: str | None = Query(None), user: User = Depends(require_user), db: Session = Depends(get_db)) -> Response:  # 导出同样受登录保护。
        if batch_id is not None:
            active_batch(db.get(ImportBatch, batch_id))  # 显式指定停用批次时与列表保持相同错误。
        query = checked_review_filter(batch_id, sku_code, start_at, end_at, action).join(ImportBatch, Review.batch_id == ImportBatch.id).where(ImportBatch.rule_version == "5")  # 无筛选导出也排除旧版记录。
        rows = db.scalars(query.order_by(Review.created_at.asc(), Review.id.asc())).all()  # 按时间先后保留历史先后顺序。
        return Response(content=export_csv(rows).encode("utf-8"), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="review-results.csv"'})  # 内存中的 CSV 用普通响应返回，不把内容误当作文件路径。

    @app.post("/api/documents")  # 登录后登记 Markdown 资料。
    def create_document(body: DocumentCreate, request: Request, background: BackgroundTasks, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
        db.commit()
        db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK_ID})
        row = Document(category=body.category, title=body.title, content=body.content, file_name=f"{uuid4().hex}.md", text_version=1, index_status="queued")
        db.add(row)
        db.flush()
        queued = []
        save_document(db, settings.document_dir, row, previous=None, enqueue=lambda session: queued.append(enqueue_build(session)))
        background.add_task(launch_build, request.app.state.embedding_provider, settings.embedding_dimensions)
        return success(request, {**document_data(row, include_content=True), "index_build_id": queued[0].id})

    @app.post("/api/documents/upload")
    async def upload_document(request: Request, background: BackgroundTasks, file: UploadFile = File(...), title: str | None = Form(None), category: str = Form("general"), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
        name = file.filename or ""
        if not name.lower().endswith(".md") or name in {".md", "..md"} or "/" in name or "\\" in name or "\x00" in name or any(ord(char) < 32 for char in name):
            raise HTTPException(status_code=422, detail="只允许安全文件名的 .md 文件")
        content = await file.read(MAX_MARKDOWN_BYTES + 1)
        if len(content) > MAX_MARKDOWN_BYTES:
            raise HTTPException(status_code=422, detail="Markdown 正文不能超过 256 KiB")
        try:
            decoded = content.decode("utf-8")
        except UnicodeError:
            raise HTTPException(status_code=422, detail="正文必须是有效的 UTF-8 文本") from None
        try:
            body = DocumentCreate(title=title if title is not None else name[:-3], category=category, content=decoded)
        except ValueError:
            raise HTTPException(status_code=422, detail="资料字段不合法") from None
        return await anyio.to_thread.run_sync(create_document, body, request, background, user, db)


    @app.get("/api/documents")  # 登录后分页查看全部已登记资料。
    def list_documents(request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 使用已有列表接口的翻页契约。
        total = db.scalar(select(func.count()).select_from(Document))  # 总数不受当前页大小影响。
        rows = db.scalars(select(Document).order_by(Document.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()  # 新登记的资料先显示。
        return {"data": {"items": [document_data(row) for row in rows]}, "meta": {"request_id": request.state.request_id, "page": page, "page_size": page_size, "total": total}}  # 列表不返回大段 Markdown 正文。

    @app.post("/api/documents/reindex")
    def reindex_documents(request: Request, background: BackgroundTasks, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
        if settings.embedding_dimensions != VECTOR_DIMENSIONS:
            raise HTTPException(status_code=422, detail="向量维度与数据库索引不匹配")
        task = start_build(db)
        background.add_task(launch_build, request.app.state.embedding_provider, settings.embedding_dimensions)
        return success(request, build_data(task))

    @app.get("/api/documents/reindex/current")
    def reindex_current(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
        task = current_build(db)
        return success(request, build_data(task) if task else None)


    @app.get("/api/documents/reindex/{task_id}")  # 在资料详情路由之前注册任务查询。
    def reindex_status(task_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 读取任务的实时进度与结果。
        task = db.get(IndexBuild, task_id) if task_id > 0 else None  # 不存在任务不冒充完成。
        if task is None:  # 无效任务返回统一 404。
            raise HTTPException(status_code=404, detail="重建任务不存在")  # 不泄漏内部数据库异常。
        return success(request, build_data(task))  # 返回构建中、成功或失败。

    @app.get("/api/documents/search")  # 为下一任务提供只读的混合检索接口。
    def search_documents(request: Request, q: str = Query(min_length=2, max_length=200), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 未登录不可访问资料引用。
        return success(request, retrieve(db, q, request.app.state.embedding_provider, settings.embedding_dimensions))  # 返回真实片段或明确空状态。

    @app.get("/api/documents/{document_id}")  # 按数据库主键查看真实 Markdown 正文。
    def get_document(document_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 未登录时不透露资料存在性。
        row = db.get(Document, document_id) if document_id > 0 else None  # 非正编号和不存在的编号一律不存在。
        if row is None:  # 不允许将 ID 解释成磁盘路径。
            raise HTTPException(status_code=404, detail="资料不存在")  # 返回稳定的不存在状态。
        directory = document_directory(settings.document_dir)  # 仅从配置指定的目录读取 Markdown。
        try:  # 无论核对是否成功都关闭目录句柄。
            read_markdown(directory, row)  # 核对磁盘原文与已提交的文本版本一致。
        finally:  # 及时释放打开的目录。
            os.close(directory)  # 不持有跨请求目录句柄。
        return success(request, document_data(row, include_content=True))  # 返回完整正文及当前版本和索引状态。

    @app.put("/api/documents/{document_id}")
    def update_document(document_id: int, body: DocumentUpdate, request: Request, background: BackgroundTasks, user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:
        db.commit()
        db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK_ID})
        row = db.get(Document, document_id, with_for_update=True) if document_id > 0 else None
        if row is None:
            raise HTTPException(status_code=404, detail="资料不存在")
        previous = row.content
        task_id = None
        if body.content != previous:
            row.content = body.content
            row.text_version += 1
            row.index_status = "queued"
            row.index_error = None
            row.updated_at = datetime.now(timezone.utc)
            queued = []
            save_document(db, settings.document_dir, row, previous=previous, enqueue=lambda session: queued.append(enqueue_build(session)))
            task_id = queued[0].id
            background.add_task(launch_build, request.app.state.embedding_provider, settings.embedding_dimensions)
        else:
            db.commit()
        return success(request, {**document_data(row, include_content=True), "index_build_id": task_id})


    return app  # 将完成路由及安全中间件配置的应用交给 ASGI。


app = create_app()  # 供 uvicorn 的 app.main:app 路径直接加载。
