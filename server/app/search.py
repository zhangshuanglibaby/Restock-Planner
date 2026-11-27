"""业务资料分片、可替换的向量适配器与混合检索。"""  # 只引用已激活版本的真实原文。
import math  # 拒绝非有限或全零向量。
import re  # 识别标题、段落与中文连续词项。
from datetime import datetime, timezone  # 记录重建完成的时间。
import httpx  # 通过有超时的 HTTP 请求调用用户提供的向量端点。
from sqlalchemy import delete, func, or_, select, text, update  # 事务锁、大小写无关词项与 pgvector 近邻查询都在数据库执行。
from sqlalchemy.orm import Session  # 每项操作独立使用数据库会话。
from app.config import Settings  # 由环境变量提供模型连接参数。
from app.db import SessionLocal, engine  # 后台任务使用与 HTTP 请求分开的会话。
from app.models import Document, DocumentChunk, IndexBuild  # 对照正文版本保存真实分片。


VECTOR_DIMENSIONS = 1024  # 当前数据库向量列固定为 1024 维，更换须迁移。
LOCK_ID = 20261122  # 序列化排队、版本写入和任务终态。
WORKER_LOCK_ID = 20261123  # 跨进程会话锁覆盖整个网络构建，不占用写事务。


class EmbeddingFailure(Exception):  # 外部请求失败统一转为不含密钥的类别。
    pass  # 不保存原始异常或第三方响应体。


class VolcEmbeddings:  # 仅适配火山引擎多模态文本向量 HTTP 协议。
    def __init__(self, settings: Settings):  # 不在类中硬编码真实地址、密钥或模型名称。
        self.settings = settings  # 在发请求前检查配置齐全。

    def embed(self, value: str) -> list[float]:  # 文本与查询使用同一个模型和维度。
        if not all((self.settings.embedding_url, self.settings.embedding_model, self.settings.embedding_api_key)):  # 没有真实配置时不伪造网络结果。
            raise EmbeddingFailure("向量模型未配置")  # 可控替身可由应用依赖注入。
        try:  # 原始第三方错误可能含密钥，绝不向上抛出原文。
            with httpx.Client(timeout=self.settings.embedding_timeout_seconds) as client:  # 每个请求有显式超时。
                response = client.post(self.settings.embedding_url, headers={"Authorization": f"Bearer {self.settings.embedding_api_key}"}, json={"model": self.settings.embedding_model, "input": [{"type": "text", "text": value}], "dimensions": self.settings.embedding_dimensions})  # 多模态接口需要文本块数组和显式向量维度。
                response.raise_for_status()  # 非成功响应按受控错误处理。
                result = response.json()["data"]["embedding"]  # 多模态响应的向量位于 data 对象内。
        except Exception:  # 网络、超时、协议不兼容统一遮蔽原始响应。
            raise EmbeddingFailure("向量模型请求失败或超时") from None  # 不让异常链记录敏感请求信息。
        return checked_vector(result, self.settings.embedding_dimensions)  # 输出必须匹配已配置维度。


def checked_vector(value: object, dimensions: int) -> list[float]:  # 写库前和查询前都校验维度和数值。
    if not isinstance(value, (list, tuple)) or len(value) != dimensions or dimensions != VECTOR_DIMENSIONS:  # 拒绝与数据库列不一致的模型。
        raise EmbeddingFailure("向量维度不匹配")  # 不激活错误尺寸的分片。
    try:  # 字符串或异常数值不能混入向量列。
        numbers = [float(item) for item in value]  # 统一成 PostgreSQL 可接受的浮点数。
    except (TypeError, ValueError, OverflowError):  # 不向接口返回原始模型输出。
        raise EmbeddingFailure("向量内容不合法") from None  # 仅返回受控原因。
    if not all(math.isfinite(item) for item in numbers) or not any(item != 0 for item in numbers):  # 禁止 NaN、无穷和零向量。
        raise EmbeddingFailure("向量内容不合法")  # 余弦距离要求有效非零向量。
    return numbers  # 向量可以用于 pgvector 的余弦距离。


def paragraphs(content: str) -> list[tuple[int, str, str]]:  # 保留 Markdown 标题和段落顺序。
    chunks = []  # 每项包含位置、最近标题和原文片段。
    heading = ""  # 标题前的正文仍可检索。
    block = []  # 以空白行或标题作为分片边界。
    def flush() -> None:  # 将当前非空段落写入候选列表。
        if block:  # 空白段不需要生成引用。
            chunks.append((len(chunks) + 1, heading, "\n".join(block)))  # 保留原文行内换行。
            block.clear()  # 下一段从空列表开始。
    for line in content.splitlines():  # 按 Markdown 的真实行序扫描。
        if re.match(r"^#{1,6}\s+", line):  # Markdown 标题改变后续段落的出处。
            flush()  # 标题前一段使用旧标题。
            heading = line.lstrip("# ").strip()  # 标题名称作为位置元数据。
        elif not line.strip():  # 空白行标记段落结束。
            flush()  # 空行本身不进入引用片段。
        else:  # 普通正文行保留实际文本。
            block.append(line)  # 不替换来源文字。
    flush()  # 最后一段通常不以空行结尾。
    return chunks  # 空文档可合法产生零片段。


def build_data(row: IndexBuild) -> dict:  # 状态查询与触发响应共用契约。
    return {"id": row.id, "status": row.status, "error": row.error, "document_count": row.document_count, "completed_count": row.completed_count, "created_at": row.created_at.isoformat(), "finished_at": row.finished_at.isoformat() if row.finished_at else None}  # 不包含密钥或原始异常。


def enqueue_build(db: Session) -> IndexBuild:
    """Call under LOCK_ID in the same transaction as a document save."""
    task = db.scalar(select(IndexBuild).where(IndexBuild.status == "queued").order_by(IndexBuild.id.desc()).limit(1))
    if task is None:
        task = IndexBuild(status="queued", snapshot=[], document_count=0, completed_count=0)
        db.add(task)
        db.flush()
    rows = db.scalars(select(Document).order_by(Document.id)).all()
    task.snapshot = [[row.id, row.text_version] for row in rows]
    task.document_count = len(rows)
    for row in rows:
        if row.active_index_version != row.text_version:
            row.index_status = "queued"
            row.index_error = None
    return task


def start_build(db: Session) -> IndexBuild:
    """Manual retry uses the same coalesced queue as automatic writes."""
    db.commit()
    with db.begin():
        db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK_ID})
        task = enqueue_build(db)
    return task


def current_build(db: Session) -> IndexBuild | None:
    return db.scalar(select(IndexBuild).order_by(IndexBuild.id.desc()).limit(1))


def drain_builds(provider: object, dimensions: int) -> None:
    """One worker across processes; drain coalesced latest snapshots after each build."""
    with engine.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(:lock)"), {"lock": WORKER_LOCK_ID})
        connection.commit()
        try:
            with SessionLocal.begin() as db:
                db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK_ID})
                stale = db.scalars(select(IndexBuild).where(IndexBuild.status == "building")).all()
                for old in stale:
                    old.status = "failed"
                    old.error = "构建进程已中断"
                    old.finished_at = datetime.now(timezone.utc)
                if stale:
                    enqueue_build(db)
                db.execute(update(Document).where(Document.index_status == "building").values(index_status="queued" if stale else "failed"))
            while True:
                with SessionLocal.begin() as db:
                    db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK_ID})
                    task = db.scalar(select(IndexBuild).where(IndexBuild.status == "queued").order_by(IndexBuild.id).limit(1))
                    if task is None:
                        return
                    rows = db.scalars(select(Document).order_by(Document.id).with_for_update()).all()
                    task.snapshot = [[row.id, row.text_version] for row in rows]
                    task.document_count = len(rows)
                    task.completed_count = 0
                    task.status = "building"
                    for row in rows:
                        if row.active_index_version != row.text_version:
                            row.index_status = "building"
                    task_id = task.id
                run_build(task_id, provider, dimensions)
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:lock)"), {"lock": WORKER_LOCK_ID})
            connection.commit()


def run_build(task_id: int, provider: object, dimensions: int) -> None:  # 后台逐篇向量化并在末尾原子激活。
    try:  # 任何构建异常均不得切换半成品。
        with SessionLocal() as db:  # 后台不复用已经关闭的请求会话。
            task = db.get(IndexBuild, task_id)  # 取得触发时锁内记录的版本目标。
            snapshot = [(row.id, row.text_version, row.content) for row in db.scalars(select(Document).order_by(Document.id)).all()]  # 取得当前正文版本快照。
            if [[document_id, version] for document_id, version, _ in snapshot] != task.snapshot:  # 构建期间的写入由排队任务处理。
                raise EmbeddingFailure("资料在构建期间发生变化")
            db.rollback()  # 网络调用期间不持有数据库读取事务。
            prepared = []  # 先在内存中完成全部模型调用，避免写入半成品。
            if not any(paragraphs(content) for _, _, content in snapshot):  # 没有实际片段时也须检查模型是否可用。
                checked_vector(provider.embed("业务资料检索连通性验证"), dimensions)  # 空库构建不能假装已验证连通性。
            for document_id, version, content in snapshot:  # 对每篇 Markdown 依次切分并嵌入。
                for position, heading, fragment in paragraphs(content):  # 每段都有明确位置和实际原文。
                    vector = checked_vector(provider.embed(fragment), dimensions)  # 替身和真实适配器都遵守同样维度校验。
                    prepared.append(DocumentChunk(document_id=document_id, text_version=version, position=position, heading=heading, content=fragment, embedding=vector))  # 暂存候选分片。
                task = db.get(IndexBuild, task_id)  # 每篇处理完成后读取此次任务。
                task.completed_count += 1  # 进度由成功处理的资料数表示。
                db.commit()  # 提交进度，供并行查询读取且不占用网络调用期间的事务。
            with db.begin():  # 验证快照、入库与指针切换同属单一提交。
                db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK_ID})  # 与创建任务串行化。
                rows = db.scalars(select(Document).order_by(Document.id).with_for_update()).all()  # 阻止并发编辑穿插验证与激活。
                if [(row.id, row.text_version, row.content) for row in rows] != snapshot:
                    raise EmbeddingFailure("资料在构建期间发生变化")
                for row in rows:  # 删除同版本旧候选，仅对本次版本重新建库。
                    db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == row.id, DocumentChunk.text_version == row.text_version))  # 旧活跃版本仅在完整事务提交后被替换。
                db.add_all(prepared)  # 保存已经通过维度校验的所有片段。
                db.flush()  # 数据库向量类型与唯一约束必须全部验证成功。
                for row in rows:  # 此刻才能将完整新版本设为可检索。
                    row.active_index_version = row.text_version  # 原子激活新版本指针。
                    row.index_status = "updated"  # 明确告知资料已同步。
                    row.index_error = None  # 成功清除上一次失败。
                task = db.get(IndexBuild, task_id)  # 更新任务的最终可查询状态。
                task.status = "updated"  # 与所有资料指针同时提交。
                task.finished_at = datetime.now(timezone.utc)  # 记录成功完成时刻。
    except Exception as error:  # 网络、维度、数据库或并发编辑失败都不激活。
        reason = str(error) if isinstance(error, EmbeddingFailure) else "索引构建失败"  # 仅可信错误允许进入状态。
        with SessionLocal.begin() as db:  # 使用新事务登记失败，不保存原异常或密钥。
            db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK_ID})  # 与新任务创建串行化，防止旧任务失败覆盖新任务状态。
            task = db.get(IndexBuild, task_id)  # 读取已经提交的任务。
            task.status = "failed"  # 标记任务失败供轮询。
            task.error = reason  # 只保存固定错误文字。
            task.finished_at = datetime.now(timezone.utc)  # 明确失败的结束时间。
            for document_id, version in task.snapshot:  # 仅处理触发任务时所涉及的目标资料。
                row = db.get(Document, document_id, with_for_update=True)  # 锁住目标记录避免覆盖并发编辑。
                if row is not None and row.text_version == version and row.index_status == "building":
                    row.index_status = "failed"  # 保留旧活跃索引版本。
                    row.index_error = reason  # 让文档列表显示落后原因。


def terms(value: str) -> set[str]:  # 为中文和精确编号生成不依赖 PostgreSQL 默认分词的词项。
    tokens = re.findall(r"[a-zA-Z]+[-_0-9a-zA-Z]*|[一-鿿]+", value.lower())  # 编号整体保留、汉字按连续段提取。
    return {part for token in tokens for part in ([token] if not re.fullmatch(r"[一-鿿]+", token) else [token[index:index + 2] for index in range(len(token) - 1)]) if len(part) >= 2}  # 中文双字匹配同义问题中的关键字。


def retrieve(db: Session, query: str, provider: object, dimensions: int, limit: int = 5) -> dict:  # 合并关键词与语义召回并去重。
    active = db.scalars(select(Document).where(Document.index_status == "updated", Document.active_index_version == Document.text_version)).all()  # 正文变更立即隐藏旧引用。
    versions = {row.id: row.active_index_version for row in active}  # 文本编辑不会更改旧版指针。
    if not versions:  # 未建立任何索引时无需调用外部模型。
        return {"status": "unbuilt", "items": []}  # 不伪造资料。
    needle = terms(query)  # 提取中文双字词项和完整编号。
    codes = {item for item in needle if re.fullmatch(r"[a-z]+[-_][0-9a-z]+", item)}  # 编号必须逐字命中，不能由近义向量替代。
    if not needle:  # 过短或无效问题没有可可靠匹配的依据。
        return {"status": "no_evidence", "items": []}  # 不进行无意义的语义召回。
    if dimensions != VECTOR_DIMENSIONS:  # 错误配置不能让数据库执行维度不同的距离计算。
        return {"status": "embedding_unavailable", "items": []}  # 显式表明检索故障而非无资料。
    try:  # 模型连接不可用时不返回未经语义验证的混合结果。
        vector = checked_vector(provider.embed(query), dimensions)  # 查询也必须使用相同维度。
    except EmbeddingFailure:  # 不泄漏模型调用的原始异常。
        return {"status": "embedding_unavailable", "items": []}  # 明确区分无依据与检索故障。
    conditions = [func.lower(DocumentChunk.content).contains(term, autoescape=True) | func.lower(DocumentChunk.heading).contains(term, autoescape=True) for term in needle]  # 中文与大小写无关的完整编号都从活跃分片召回。
    active_filter = or_(*((DocumentChunk.document_id == document_id) & (DocumentChunk.text_version == version) for document_id, version in versions.items()))  # 必须逐文档绑定指针，不能交叉匹配其他资料的同号版本。
    lexical_rows = db.scalars(select(DocumentChunk).where(active_filter, or_(*conditions)).order_by(DocumentChunk.id).limit(200)).all()  # 避免高相似无关片段挤掉词项命中。
    distance = DocumentChunk.embedding.cosine_distance(vector)  # pgvector 在数据库侧计算向量余弦距离。
    semantic_rows = db.execute(select(DocumentChunk, distance.label("distance")).where(active_filter).order_by(distance).limit(200)).all()  # 有界语义召回。
    candidates = {chunk.id: (chunk, float(value)) for chunk, value in semantic_rows}  # 用分片 ID 对两路结果去重。
    for chunk in lexical_rows:  # 词项召回可命中语义列表之外的片段。
        if chunk.id not in candidates:  # 避免重复返回同一个出处。
            candidates[chunk.id] = (chunk, float(db.scalar(select(distance).where(DocumentChunk.id == chunk.id))))  # 给精确词项命中补充真实语义距离。
    found = []  # 按证据相关度排列，去重后返回。
    titles = {row.id: row.title for row in active}  # 标题来自已登记文档。
    for chunk, semantic_distance in candidates.values():  # 语义和词项结果合并到同一个分片。
        if versions.get(chunk.document_id) != chunk.text_version:  # 排除别的资料恰好有同一个版本号的分片。
            continue  # 不返回未激活候选。
        matched = needle & terms(chunk.content + " " + chunk.heading + " " + titles[chunk.document_id])  # 中文、标题和精确编号均可命中。
        if codes and not codes <= terms(chunk.content):  # 精确编号必须出现在片段原文，不以标题冒充出处。
            continue  # 只允许引用真正包含该编号的原文。
        lexical = bool(matched & terms(chunk.content + " " + chunk.heading))  # 只把片段正文或所在标题的实际词项当作关键词证据。
        if not lexical and semantic_distance > 0.35:  # 相似度不足时不能捏造引用。
            continue  # 对无关联问题明确返回空。
        score = (1 - float(semantic_distance)) + (min(len(matched), 5) * 0.1)  # 结合语义距离与词项重合度。
        found.append((score, chunk))  # 同一分片只出现一次。
    found.sort(key=lambda item: (-item[0], item[1].document_id, item[1].position))  # 稳定排序便于复核。
    items = [{"document_id": chunk.document_id, "title": titles[chunk.document_id], "heading": chunk.heading, "position": chunk.position, "text_version": chunk.text_version, "index_version": chunk.text_version, "content": chunk.content} for score, chunk in found[:limit]]  # 返回可追溯的真实出处与原文。
    return {"status": "ok" if items else "no_evidence", "items": items}  # 空命中与索引故障可区分。
