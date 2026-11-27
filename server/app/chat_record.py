"""将每轮问答的开始与结束写入独立事务，避免长连接占用数据库事务。"""  # 客户端断开后仍能追溯失败或中断状态。
from datetime import datetime, timezone  # 为终态保存带时区的结束时间。
from time import monotonic  # 耗时不受系统时钟跳变影响。
from app.db import SessionLocal  # SSE 生命周期使用独立会话写库。
from app.models import AIRun, ChatMessage  # 一次请求对应一条运行和一条问答消息。
PROMPT_VERSION = "7"  # 大白话优先；公式字母必须先解释清楚。
def begin_chat(batch_id: int, sku_code: str, user_id: int, request_id: str, question: str, model: str | None, rule_version: str) -> float:  # 在流打开前提交生成中状态。
    with SessionLocal.begin() as db:  # 两条记录原子写入，同一请求 ID 关联。
        db.add(AIRun(request_id=request_id, batch_id=batch_id, sku_code=sku_code, user_id=user_id, status="generating", model=model, tool_trace=[], search_hits=[], rule_version=rule_version, index_version={}, prompt_version=PROMPT_VERSION))  # 先建立诊断主记录。
        db.add(ChatMessage(batch_id=batch_id, sku_code=sku_code, user_id=user_id, request_id=request_id, question=question, status="generating", references=[], rule_version=rule_version, index_version={}, prompt_version=PROMPT_VERSION))  # 问题在请求被接受时即被持久化。
    return monotonic()  # 从提交后开始计时，记录真实工作流与模型耗时。
def finish_chat(request_id: str, trace: dict, started: float, completed: bool, interrupted: bool) -> None:  # 终态统一处理成功、故障和客户端断开。
    status = "interrupted" if interrupted else "completed" if completed and trace.get("status") == "completed" else "failed"  # 不能凭部分文本或未完成的 done 判断成功。
    now = datetime.now(timezone.utc)  # 对消息和诊断使用完全相同的结束时刻。
    with SessionLocal.begin() as db:  # 状态与诊断在同一事务中提交。
        run = db.get(AIRun, request_id)  # 精确定位本次服务端生成的请求编号。
        if run is None:  # 初始事务没有成功时不制造孤立记录。
            return  # 维持数据库原先的真实状态。
        message = run.message  # 复合关联确保只取得同一批次 SKU 的问题。
        run.status = status  # 失败或客户端中断绝不误标完成。
        run.tool_trace = trace.get("tool_trace", [])  # 已运行工具的顺序和耗时是真实轨迹。
        run.search_hits = trace.get("search_hits", [])  # 只记录实际检索命中，不补造来源。
        run.rule_version = trace.get("rule_version", run.rule_version)  # 优先保存本轮真正读取的计算规则。
        run.index_version = trace.get("index_version", {})  # 每份引用按实际索引版本固化。
        usage = trace.get("usage", {})  # 模型未提供 token 时保持数据库空值。
        run.input_tokens = usage.get("input_tokens")  # 只采纳第三方真实回传用量。
        run.output_tokens = usage.get("output_tokens")  # 不用字符串长度推算 token。
        run.model = usage.get("model", run.model)  # 有真实回传的模型 ID 时覆盖配置标识。
        run.latency_ms = round((monotonic() - started) * 1000)  # 毫秒耗时可用于故障定位。
        run.error = "客户端连接中断" if interrupted else trace.get("error") if status == "failed" else None  # 故障只保存受控摘要。
        run.finished_at = now  # 运行终态时间用于回看。
        if message is None:  # 没有对应运营消息时只保留诊断。
            return
        if status != "completed":  # 失败与中断不进入运营历史，避免用户反复点失败记录。
            db.delete(message)  # 诊断记录 AIRun 仍保留供工程排查。
            return
        message.status = status  # 仅成功回答进入历史。
        message.answer = trace.get("answer")  # 完整回答才写入正文。
        message.references = trace.get("references", [])  # 仅完整回答附带已验证引用。
        message.rule_version = run.rule_version  # 保留该轮规则版本快照。
        message.index_version = run.index_version  # 历史引用版本不随重建更改。
        message.finished_at = now  # 将完成时间与诊断关联。
