"""固定问题组通过现有只读问答图执行，评测结果与运营消息分开保存。"""  # 仅自动判断可复核的数字和引用事实。
import json  # 解析工作流实际输出的 SSE 事件。
from datetime import datetime, timedelta, timezone  # 固定运行期限和终态时间。
from threading import Thread  # 为阻塞的模型调用设置整轮硬等待上限。
from time import monotonic  # 独立于系统时钟计算逐例耗时。
from uuid import uuid4  # 为评测中的每次 AI 调用分配唯一请求编号。
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request  # 注册管理员专用路由。
from pydantic import BaseModel, Field  # 限制评测目标及人工复核输入。
from sqlalchemy import func, select, text  # 稳定分页和跨进程事务锁。
from sqlalchemy.orm import Session  # 显式标注数据库会话。
from app.chat import stream_chat  # 实际运行与运营相同的只读图和模型校验。
from app.chat_history import require_admin  # 复用工程接口的管理员身份验证。
from app.chat_record import PROMPT_VERSION  # 保留与实际提示词一致的版本号。
from app.config import get_settings  # 获取向量维度及运行超时。
from app.db import SessionLocal, get_db  # 后台任务使用独立的短事务。
from app.models import AIRun, CurrentBatch, EvaluationCase, EvaluationRun, ImportBatch, SKU, User  # 固化运行、案例和请求关联。
from app.sku_decisions import load_decisions  # 独立计算可复核的业务预期。
router = APIRouter()  # 注册触发、历史、详情和人工复核接口。
LOCK_ID = 20261123  # 使用全库唯一事务锁串行化并发启动。
CASES = (("recommendation", "参考补货量一般是按什么规则算出来的？", False), ("decision", "风险状态和覆盖天数、交期有什么关系？", False), ("policy", "当前补货有哪些政策依据？", False))  # 固定为规则解释题，答案由实际模型产生。
class EvaluationInput(BaseModel):  # 客户端仅选择已导入的批次与 SKU，不提交答案或标准。
    batch_id: int | None = Field(default=None, gt=0)  # 省略时使用当前批次快照。
    sku_code: str = Field(min_length=1, max_length=80)  # 固定一组问题所针对的 SKU。
class ReviewInput(BaseModel):  # 人工只可标注已失败用例，不覆盖自动判定。
    note: str = Field(min_length=1, max_length=2000)  # 保存失败原因或核查结论。
def run_data(row: EvaluationRun) -> dict:  # 列表与详情共享运行元数据。
    return {"id": row.id, "batch_id": row.batch_id, "started_by": row.started_by, "status": row.status, "error": row.error, "created_at": row.created_at.isoformat(), "deadline_at": row.deadline_at.isoformat(), "finished_at": row.finished_at.isoformat() if row.finished_at else None}  # 明确暴露运行期限和失败状态。
def case_data(row: EvaluationCase) -> dict:  # 详情中完整展示逐例输入、输出及客观判定。
    return {"id": row.id, "case_id": row.case_id, "batch_id": row.batch_id, "sku_code": row.sku_code, "question": row.question, "expected_checks": row.expected_checks, "checks": row.checks, "answer": row.answer, "references": row.references, "status": row.status, "latency_ms": row.latency_ms, "error": row.error, "ai_request_id": row.ai_request_id, "model": row.model, "rule_version": row.rule_version, "index_version": row.index_version, "prompt_version": row.prompt_version, "review_note": row.review_note, "reviewer_id": row.reviewer_id, "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None}  # 人工说明独立于机器结果。
def expire_run(db: Session, row: EvaluationRun, now: datetime) -> None:  # 后台进程退出后由读取或再次触发识别过期运行。
    if row.status != "running" or row.deadline_at > now:  # 未过期运行仍占用启动名额。
        return  # 不干扰尚在时限内的任务。
    row.status = "failed"  # 超时不是成功。
    row.error = "评测运行超时"  # 错误信息固定且不含模型原始响应。
    row.finished_at = now  # 保留检测超时的时间。
    for case in db.scalars(select(EvaluationCase).where(EvaluationCase.run_id == row.id, EvaluationCase.status == "pending")).all():  # 只处理尚未完成的用例。
        case.status = "timeout"  # 每例超时明确失败。
        case.error = "评测运行超时"  # 详情不能把未执行案例当作通过。
        if case.ai_request_id:  # 已实际启动的 AI 请求不能永久显示生成中。
            ai = db.get(AIRun, case.ai_request_id)  # 取得本例已提交的诊断。
            ai.status = "failed"  # 超时不能是已完成的 AI 调用。
            ai.error = "评测运行超时"  # 保留受控故障原因。
            ai.finished_at = now  # 固定诊断终态时间。
def execute_case(case: EvaluationCase, provider: object, model: object, dimensions: int, deadline: datetime, request_id: str) -> dict:  # 在线程中运行真实图，不创建运营消息。
    trace: dict = {}  # 工具与模型生成的实际诊断数据仅在本例内共享。
    started = monotonic()  # 单次工作流开始计时。
    result: dict = {"request_id": request_id, "trace": trace, "events": [], "latency_ms": None}  # 留给外层限时等待读取。
    try:  # 即使迭代失败也要形成可持久化的失败结果。
        source = stream_chat(case.batch_id, case.sku_code, case.question, request_id, provider, dimensions, model, trace, include_history=False)  # 工作流每例重取真实 SKU 和活跃索引，不读取运营对话。
        for chunk in source:  # 实际耗尽 SSE 生成器才可能获得 done。
            if datetime.now(timezone.utc) >= deadline:  # 不再消费超过整轮期限的模型流。
                raise TimeoutError("评测运行超时")  # 未完成回答不计通过。
            name, payload = chunk.strip().split("\n", 1)  # 工作流每次产出一个明确事件。
            result["events"].append((name.removeprefix("event: "), json.loads(payload.removeprefix("data: "))))  # 保留实际输出供客观核对。
    except TimeoutError:  # 整轮截止时保存明确超时结果。
        result["timeout"] = True  # 不把超时当普通回答失败。
    except Exception:  # 数据库或模型意外故障不泄漏内部细节。
        result["error"] = "评测问答服务暂时不可用"  # 不记录可能包含密钥的异常原文。
    finally:  # 未完成和故障都记录已消耗的时间。
        result["latency_ms"] = round((monotonic() - started) * 1000)  # 逐例真实耗时。
    return result  # 只有外层在时限内取得结果才会写库。
def grade(case: EvaluationCase, result: dict) -> tuple[str, dict, str | None, list, str | None]:  # 自动检查仅覆盖数字与引用的客观事实。
    events = result["events"]  # 从工作流实际事件取得输出，不读取预设答案。
    trace = result["trace"]  # 检索命中和版本来自真实执行过程。
    answer = "".join(payload["text"] for name, payload in events if name == "delta")  # 合并已输出的增量文本。
    references = next((payload["items"] for name, payload in events if name == "references"), [])  # 仅保留实际发出的引用。
    if result.get("timeout"):  # 超时后迟到的片段不应当成完成输出。
        references = []  # 超时案例不展示未验证的引用。
    completed = not result.get("timeout") and bool(events) and events[-1][0] == "done" and trace.get("status") == "completed" and trace.get("answer") == answer  # 双重确认完整终止。
    hits = trace.get("search_hits", [])  # 真实检索命中是引用唯一可信来源。
    citations_valid = references == hits and references == trace.get("references", [])  # 必须与当轮真实命中内容及版本逐项一致，不接受伪造或漏报。
    checks = {"workflow_completed": completed, "reference_from_hits": citations_valid}  # 助手改为规则解释后，不再把建议量一致性作为硬门槛。
    failure = result.get("error") or trace.get("error") or (events[-1][1].get("message") if events and events[-1][0] == "error" else None)  # 优先保留受控的工作流错误。
    status = "timeout" if result.get("timeout") else "passed" if all(checks.values()) and not failure else "failed"  # 不可用、超时和检查失败都不能通过。
    if status == "failed" and failure is None:  # 客观检查失败也需要可读的失败项。
        failure = "客观检查未通过"  # 详情中的检查项提供具体布尔结果。
    return status, checks, answer or None, references, "评测运行超时" if status == "timeout" else failure  # 失败时保留已实际输出的文本供排查，但以状态标明它并非完整回答。
def _run_evaluation(run_id: int, provider: object, model: object, dimensions: int) -> None:  # 内部执行逐例实际工作流。
    with SessionLocal() as db:  # 首先读取已经提交的运行与案例快照。
        run = db.get(EvaluationRun, run_id)  # 不从当前批次指针重新选目标。
        deadline = run.deadline_at  # 整轮期限由启动时确定。
        started_by = run.started_by  # 在会话关闭前保留管理员编号。
        case_ids = db.scalars(select(EvaluationCase.id).where(EvaluationCase.run_id == run_id).order_by(EvaluationCase.id)).all()  # 固定执行次序。
    for case_id in case_ids:  # 逐例运行以避免重复并发占用模型。
        with SessionLocal() as db:  # 模型 I/O 期间不持有数据库连接或事务。
            row = db.get(EvaluationCase, case_id)  # 取出输入与预期快照。
            if row.status != "pending":  # 过期任务已经被其他请求标记时不再执行。
                break  # 不覆盖已终结的运行。
            db.expunge(row)  # 脱离短数据库会话供线程使用。
        remaining = (deadline - datetime.now(timezone.utc)).total_seconds()  # 对全部案例共享一个期限。
        if remaining <= 0:  # 未启动本例就已超过期限。
            with SessionLocal.begin() as db:  # 原子终结所有尚未执行的案例。
                expire_run(db, db.get(EvaluationRun, run_id), datetime.now(timezone.utc))  # 失败状态可立即查询。
            return  # 不调用模型。
        request_id = uuid4().hex  # 即使模型一直阻塞也能关联本次实际启动的 AI 请求。
        with SessionLocal.begin() as db:  # 在运行前提交生成中诊断，以便超时后仍可追踪。
            db.add(AIRun(request_id=request_id, batch_id=row.batch_id, sku_code=row.sku_code, user_id=started_by, status="generating", model=type(model).__name__, tool_trace=[], search_hits=[], rule_version=row.rule_version, index_version={}, prompt_version=PROMPT_VERSION))  # 不创建运营 ChatMessage。
            db.get(EvaluationCase, case_id).ai_request_id = request_id  # 案例先关联本次请求编号。
        output: dict = {}  # 工作线程仅写入局部结果，不接触评测表。
        def work() -> None:  # 模型超时后迟到的结果不会修改数据库。
            output["result"] = execute_case(row, provider, model, dimensions, deadline, request_id)  # 执行同一只读图。
        thread = Thread(target=work, daemon=True)  # 阻塞适配器不能无限占住后台任务。
        thread.start()  # 启动单例模型调用。
        thread.join(timeout=remaining)  # 整轮达到期限后停止等待，不宣称已取消上游调用。
        result = output.get("result") if not thread.is_alive() else None  # 迟到结果不再被提交。
        if result is None:  # 模型未能在期限内完成。
            with SessionLocal.begin() as db:  # 标记整轮超时和全部未完成案例。
                active = db.get(EvaluationRun, run_id, with_for_update=True)  # 串行化超时终态。
                active.deadline_at = datetime.now(timezone.utc)  # 模型提前超过等待时限时立即视为过期。
                expire_run(db, active, datetime.now(timezone.utc))  # 不将尚未输出的片段判为通过。
            return  # 后续案例不再启动。
        status, checks, answer, references, error = grade(row, result)  # 对实际输出执行客观检查。
        trace = result["trace"]  # 只读取已执行图节点产生的诊断信息。
        with SessionLocal.begin() as db:  # 案例、AI 请求日志和终态原子提交。
            active = db.get(EvaluationRun, run_id, with_for_update=True)  # 与超时检测串行化。
            expire_run(db, active, datetime.now(timezone.utc))  # 超过期限时先令迟到结果失效。
            current = db.get(EvaluationCase, case_id)  # 不覆盖其他请求已写的终态。
            if active.status != "running" or current.status != "pending":  # 超时的任务不得迟到变成功。
                return  # 保持失败快照。
            ai = db.get(AIRun, request_id)  # 更新启动前已提交的同一条诊断记录。
            ai.status = "completed" if trace.get("status") == "completed" and status != "timeout" else "failed"  # 完成工作流与通过评测是两种不同状态。
            ai.model = trace.get("usage", {}).get("model") or ai.model  # 有模型实际回传标识时才更新。
            ai.tool_trace = trace.get("tool_trace", [])  # 保存本例真实工具执行顺序。
            ai.search_hits = trace.get("search_hits", [])  # 保存真实命中文档快照。
            ai.latency_ms = result["latency_ms"]  # 保存实际执行毫秒数。
            ai.input_tokens = trace.get("usage", {}).get("input_tokens")  # 未提供用量则保持空值。
            ai.output_tokens = trace.get("usage", {}).get("output_tokens")  # 不估算模型输出 token。
            ai.error = error  # 错误只记录受控摘要。
            ai.rule_version = trace.get("rule_version") or row.rule_version  # 优先记录工作流实际读取的规则。
            ai.index_version = trace.get("index_version", {})  # 固化本次检索版本。
            ai.finished_at = datetime.now(timezone.utc)  # 记录实际收尾时间。
            current.status = status  # 自动失败不能被人工说明掩盖。
            current.checks = checks  # 保存分项可检查结果。
            current.answer = answer  # 保留真实输出，失败状态说明其可能不完整。
            current.references = references  # 按当轮实际输出固化引用。
            current.error = error  # 不可用时保留受控的错误。
            current.latency_ms = result["latency_ms"]  # 耗时仅来自真实执行。
            current.model = ai.model  # 模型标识随请求一起固化。
            current.rule_version = ai.rule_version  # 保留实际计算规则版本。
            current.index_version = ai.index_version  # 保留检索命中的资料版本。
        if status == "timeout":  # 即使模型自行检测到期限，运行也立即终结。
            with SessionLocal.begin() as db:  # 不等待下一次查询才显示超时。
                active = db.get(EvaluationRun, run_id, with_for_update=True)  # 锁住任务的终态。
                if active.status == "running":  # 已过期的运行不覆盖原状态。
                    active.status = "failed"  # 有超时用例的运行不能成功。
                    active.error = "评测运行超时"  # 保留统一的受控错误。
                    active.finished_at = datetime.now(timezone.utc)  # 记录终止时间。
                    for pending in db.scalars(select(EvaluationCase).where(EvaluationCase.run_id == run_id, EvaluationCase.status == "pending")).all():  # 后续用例尚未执行。
                        pending.status = "timeout"  # 未执行案例不允许留在运行中。
                        pending.error = "评测运行超时"  # 详情可解释未执行原因。
                        if pending.ai_request_id:  # 已开始的 AI 请求必须记录超时终态。
                            ai = db.get(AIRun, pending.ai_request_id)  # 精确读取该例请求。
                            ai.status = "failed"  # 不把超时称为已完成。
                            ai.error = "评测运行超时"  # 保存受控失败说明。
                            ai.finished_at = active.finished_at  # 诊断与运行在同一时刻终结。
            return  # 后续用例不再运行。
    with SessionLocal.begin() as db:  # 所有案例结束后更新运行终态。
        active = db.get(EvaluationRun, run_id, with_for_update=True)  # 不覆盖并发超时判断。
        expire_run(db, active, datetime.now(timezone.utc))  # 迟于期限即失败。
        if active.status == "running":  # 只终结仍有效的运行。
            failed = db.scalar(select(func.count()).select_from(EvaluationCase).where(EvaluationCase.run_id == run_id, EvaluationCase.status != "passed"))  # 任何失败都使整轮失败。
            active.status = "failed" if failed else "completed"  # 客观失败不能标为已通过运行。
            active.error = "部分用例未通过客观检查" if failed else None  # 整轮失败可由列表直接识别，详情保留逐项原因。
            active.finished_at = datetime.now(timezone.utc)  # 保存执行结束时刻。
def run_evaluation(run_id: int, provider: object, model: object, dimensions: int) -> None:  # 后台异常也必须形成可查询的失败终态。
    try:  # 正常逐例执行由内部函数完成。
        _run_evaluation(run_id, provider, model, dimensions)  # 复用真实图，不写运营历史。
    except Exception:  # 未预期数据库或后台故障不能泄漏原始异常。
        try:  # 尽可能在独立事务中修复运行状态。
            with SessionLocal.begin() as db:  # 不依赖故障时可能已回滚的会话。
                row = db.get(EvaluationRun, run_id, with_for_update=True)  # 只处理本次运行。
                if row is not None and row.status == "running":  # 不覆盖已成功或超时终态。
                    row.status = "failed"  # 后台异常绝不判通过。
                    row.error = "评测问答服务暂时不可用"  # 脱敏后便于管理员排查。
                    row.finished_at = datetime.now(timezone.utc)  # 固定故障收尾时间。
                    for case in db.scalars(select(EvaluationCase).where(EvaluationCase.run_id == run_id, EvaluationCase.status == "pending")).all():  # 未执行案例也应有终态。
                        case.status = "failed"  # 不让案例永远等待。
                        case.error = row.error  # 逐例给出受控故障。
                        if case.ai_request_id:  # 已启动的调用也应有诊断终态。
                            ai = db.get(AIRun, case.ai_request_id)  # 按实际请求定位。
                            ai.status = "failed"  # 不把异常流显示为生成中。
                            ai.error = row.error  # 不存原始第三方异常。
                            ai.finished_at = row.finished_at  # 与运行终态保持一致。
        except Exception:  # 即使数据库完全不可用也不能向外回显敏感错误。
            return  # 恢复后可凭持久化截止时间重新识别失败。
@router.post("/api/engineering/evaluations")  # 仅管理员可手动触发。
def start_evaluation(body: EvaluationInput, request: Request, background: BackgroundTasks, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:  # 来源与 CSRF 由既有中间件保护。
    user_id = admin.id  # 在结束鉴权读取事务前保存操作人主键。
    db.commit()  # 让锁、批次校验和启动在独立事务进行。
    with db.begin():  # 跨进程的并发检查与插入必须原子完成。
        db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK_ID})  # 锁住全局评测启动窗口。
        now = datetime.now(timezone.utc)  # 同一时刻核对旧运行期限。
        running = db.scalars(select(EvaluationRun).where(EvaluationRun.status == "running").with_for_update()).all()  # 发现其他进程的运行记录。
        if any(old.deadline_at > now for old in running):  # 有未超时的任务则不改变任何记录。
            raise HTTPException(status_code=409, detail="已有评测正在运行")  # 并发重复启动不能提交第二组任务。
        for old in running:  # 没有有效任务时才允许清理全部过期任务。
            expire_run(db, old, now)  # 旧结果明确失败而非永久占锁。
        target_id = body.batch_id or (db.get(CurrentBatch, 1).batch_id if db.get(CurrentBatch, 1) else None)  # 缺省选择当前批次。
        batch = db.get(ImportBatch, target_id) if target_id else None  # 不存在的批次不可评测。
        if batch is None:  # 不回退到其他历史数据。
            raise HTTPException(status_code=404, detail="批次不存在")  # 保持业务接口一致的 404。
        if batch.rule_version != "5":
            raise HTTPException(status_code=409, detail="旧版补货批次已停用，请导入现行规则数据")
        sku = db.scalar(select(SKU).where(SKU.batch_id == batch.id, SKU.sku_code == body.sku_code))  # 复合键限定目标。
        if sku is None:  # 同名 SKU 的其他批次不构成当前目标。
            raise HTTPException(status_code=404, detail="SKU 不存在于该批次")  # 不能生成跨批次测试数据。
        decision = load_decisions(db, batch, [sku])[0][0]  # 基准值从真正的业务规则计算。
        run = EvaluationRun(batch_id=batch.id, started_by=user_id, status="running", deadline_at=now + timedelta(seconds=get_settings().evaluation_timeout_seconds))  # 超时持久化便于进程重启后判断。
        db.add(run)  # 保存运行主记录。
        db.flush()  # 为逐例结果取得数据库运行 ID。
        for case_id, question, must_state in CASES:  # 同一 SKU 每次执行完全相同的问题组。
            db.add(EvaluationCase(run_id=run.id, case_id=case_id, batch_id=batch.id, sku_code=sku.sku_code, question=question, expected_checks={"recommendation_units": decision["recommendation_units"], "must_state_recommendation": must_state, "rule_version": decision["rule_version"]}, checks={}, status="pending", references=[], index_version={}, rule_version=decision["rule_version"], prompt_version=PROMPT_VERSION))  # 固定检查项但绝不预置答案。
    background.add_task(run_evaluation, run.id, request.app.state.embedding_provider, request.app.state.chat_model, get_settings().embedding_dimensions)  # 提交后才执行真实图。
    return {"data": run_data(run), "meta": {"request_id": request.state.request_id}}  # 立即提供运行 ID 和初始状态。
@router.get("/api/engineering/evaluations")  # 管理员分页读取历史运行。
def list_evaluations(request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:  # 页大小与既有诊断接口一致。
    rows = db.scalars(select(EvaluationRun).order_by(EvaluationRun.created_at.desc(), EvaluationRun.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()  # 稳定翻页。
    for row in rows:  # 读取时可恢复进程退出后的超时记录。
        expire_run(db, row, datetime.now(timezone.utc))  # 不让超期运行永久显示运行中。
    db.commit()  # 只有过期状态会产生更新。
    total = db.scalar(select(func.count()).select_from(EvaluationRun))  # 总数独立于本页数据。
    return {"data": {"items": [run_data(row) for row in rows]}, "meta": {"request_id": request.state.request_id, "page": page, "page_size": page_size, "total": total}}  # 与其他工程列表保持一致。
@router.get("/api/engineering/evaluations/{run_id}")  # 读取逐例详细证据。
def get_evaluation(run_id: int, request: Request, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:  # 详情同样对逐例结果分页。
    run = db.get(EvaluationRun, run_id) if run_id > 0 else None  # 非正和不存在均不返回其他运行。
    if run is None:  # 不造假运行。
        raise HTTPException(status_code=404, detail="评测运行不存在")  # 保持详情接口 404 约定。
    expire_run(db, run, datetime.now(timezone.utc))  # 纠正超过期限但未被后台终结的运行。
    db.commit()  # 使其他进程也能读取终态。
    total = db.scalar(select(func.count()).select_from(EvaluationCase).where(EvaluationCase.run_id == run_id))  # 按本次运行统计用例。
    cases = db.scalars(select(EvaluationCase).where(EvaluationCase.run_id == run_id).order_by(EvaluationCase.id).offset((page - 1) * page_size).limit(page_size)).all()  # 逐例顺序稳定。
    return {"data": {**run_data(run), "items": [case_data(row) for row in cases]}, "meta": {"request_id": request.state.request_id, "page": page, "page_size": page_size, "total": total}}  # 人工可直接对比输入和失败检查。
@router.put("/api/engineering/evaluations/{run_id}/cases/{case_id}/review")  # 开放失败项的人工复核记录。
def review_case(run_id: int, case_id: str, body: ReviewInput, request: Request, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:  # 管理员操作仍经 CSRF 和 Origin 核验。
    row = db.scalar(select(EvaluationCase).where(EvaluationCase.run_id == run_id, EvaluationCase.case_id == case_id).with_for_update())  # 只锁定这一运行中的目标案例。
    if row is None:  # 错误运行或用例不读取其他评测结果。
        raise HTTPException(status_code=404, detail="评测用例不存在")  # 明确不存在。
    if row.status not in {"failed", "timeout"}:  # 尚未完成或已通过的用例无需失败复核。
        raise HTTPException(status_code=409, detail="仅失败用例可记录人工复核")  # 不允许人为改变客观通过状态。
    if not body.note.strip():  # 纯空白文字不算复核。
        raise HTTPException(status_code=422, detail="复核说明不能为空")  # 避免伪造已复核标记。
    row.review_note = body.note.strip()  # 保存人工判断但不覆盖自动检查。
    row.reviewer_id = admin.id  # 保留实际管理员身份。
    row.reviewed_at = datetime.now(timezone.utc)  # 固定复核时间。
    db.commit()  # 提交复核说明。
    return {"data": case_data(row), "meta": {"request_id": request.state.request_id}}  # 返回独立人工记录。
