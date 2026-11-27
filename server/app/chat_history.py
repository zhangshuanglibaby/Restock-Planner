"""提供批次 SKU 对话历史和管理员专用的 AI 调用诊断查询。"""  # 只读取已持久化的消息和运行记录，不触发模型或改变业务数据。
from fastapi import APIRouter, Depends, HTTPException, Query, Request  # 建立受保护的只读路由并校验分页参数。
from sqlalchemy import func, select  # 在数据库侧计数、筛选和分页。
from sqlalchemy.orm import Session  # 注明每次请求使用的数据库会话。
from app.db import get_db  # 复用现有请求会话依赖。
from app.models import AIRun, ChatMessage, ImportBatch, SKU, User  # 使用持久化消息、调用日志和批次内 SKU 身份。
from app.security import require_user  # 无有效会话时统一拒绝匿名请求。
router = APIRouter()  # 由应用工厂注册本模块的三个只读端点。
def require_admin(user: User = Depends(require_user)) -> User:  # 工程诊断仅供已登录管理员读取。
    if user.role != "admin":  # 不将普通用户视为工程管理员。
        raise HTTPException(status_code=403, detail="仅管理员可查看 AI 调用记录")  # 阻止非管理员读取运行轨迹。
    return user  # 授权身份只用于依赖检查，不进入响应。
def conversation_data(row: ChatMessage) -> dict:  # 保留历史回答、引用快照与当时的版本信息。
    return {"id": row.id, "batch_id": row.batch_id, "sku_code": row.sku_code, "request_id": row.request_id, "question": row.question, "answer": row.answer, "references": row.references, "status": row.status, "created_at": row.created_at.isoformat(), "finished_at": row.finished_at.isoformat() if row.finished_at else None, "rule_version": row.rule_version, "index_version": row.index_version, "prompt_version": row.prompt_version}  # 运营历史只回看已完成回答。
def ai_run_data(row: AIRun, include_trace: bool = False) -> dict:  # 列表提供摘要，详情附加实际工具及检索轨迹。
    data = {"request_id": row.request_id, "batch_id": row.batch_id, "sku_code": row.sku_code, "user_id": row.user_id, "status": row.status, "model": row.model, "latency_ms": row.latency_ms, "input_tokens": row.input_tokens, "output_tokens": row.output_tokens, "token_usage": {"input_tokens": row.input_tokens, "output_tokens": row.output_tokens}, "error": row.error, "created_at": row.created_at.isoformat(), "finished_at": row.finished_at.isoformat() if row.finished_at else None, "rule_version": row.rule_version, "index_version": row.index_version, "prompt_version": row.prompt_version}  # 用真实用量组成可区分未知值的诊断快照。
    if include_trace:  # 只在管理员按请求 ID 查询时返回完整诊断证据。
        data.update({"tool_trace": row.tool_trace, "search_hits": row.search_hits})  # 不从外部重新调用工具或读取密钥。
    return data  # 返回独立的响应字典，不修改 ORM 记录。
@router.get("/api/batches/{batch_id}/skus/{sku_code}/conversations")  # 只查看路径明确指定的历史批次与 SKU。
def list_conversations(batch_id: int, sku_code: str, request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user: User = Depends(require_user), db: Session = Depends(get_db)) -> dict:  # 会话校验和分页上限沿用现有列表接口。
    batch = db.get(ImportBatch, batch_id) if batch_id > 0 else None  # 非正或不存在的批次不回退到当前批次。
    if batch is None:  # 必须先核对路径中的批次身份。
        raise HTTPException(status_code=404, detail="批次不存在")  # 与既有 SKU 详情接口保持同一错误语义。
    if batch.rule_version != "5":
        raise HTTPException(status_code=409, detail="旧版补货批次已停用，请导入现行规则数据")
    sku = db.scalar(select(SKU).where(SKU.batch_id == batch_id, SKU.sku_code == sku_code))  # SKU 编号必须属于该批次。
    if sku is None:  # 不借用别的批次中的同名 SKU。
        raise HTTPException(status_code=404, detail="SKU 不存在于该批次")  # 防止跨批次历史信息泄漏。
    condition = (ChatMessage.batch_id == batch_id, ChatMessage.sku_code == sku_code, ChatMessage.status == "completed")  # 运营历史只展示已完成回答；失败/中断在结束时已删除，旧数据也不再回看。
    total = db.scalar(select(func.count()).select_from(ChatMessage).where(*condition))  # 总数不受页大小限制。
    rows = db.scalars(select(ChatMessage).where(*condition).order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()  # 最新消息优先且以 ID 打破相同时间的并列。
    return {"data": {"batch_id": batch_id, "sku_code": sku_code, "items": [conversation_data(row) for row in rows]}, "meta": {"request_id": request.state.request_id, "page": page, "page_size": page_size, "total": total}}  # 返回与现有分页路由一致的包裹。
@router.get("/api/engineering/ai-runs")  # 工程列表不能暴露给普通运营用户。
def list_ai_runs(request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:  # 登录且管理员角色均在读取前核验。
    total = db.scalar(select(func.count()).select_from(AIRun))  # 真实统计包括失败或中断的运行。
    rows = db.scalars(select(AIRun).order_by(AIRun.created_at.desc(), AIRun.request_id.desc()).offset((page - 1) * page_size).limit(page_size)).all()  # 按时间稳定翻页并限制每页数量。
    return {"data": {"items": [ai_run_data(row) for row in rows]}, "meta": {"request_id": request.state.request_id, "page": page, "page_size": page_size, "total": total}}  # 列表仅提供安全摘要。
@router.get("/api/engineering/ai-runs/{request_id}")  # 以实际请求 ID 查看单次调用细节。
def get_ai_run(request_id: str, request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:  # 匿名和非管理员先于数据库查询被拒绝。
    row = db.get(AIRun, request_id)  # 用主键精确定位真实调用记录。
    if row is None:  # 未记录的请求不能伪造诊断结果。
        raise HTTPException(status_code=404, detail="AI 调用记录不存在")  # 与现有详情路由保持一致。
    return {"data": ai_run_data(row, include_trace=True), "meta": {"request_id": request.state.request_id}}  # 包含工具、检索、错误和版本但不包含凭据。
