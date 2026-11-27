from datetime import date, datetime, timezone  # 保存批次日期及带时区的建立时间。
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, String, Text, UniqueConstraint  # 定义数据库字段类型及约束。
from sqlalchemy.dialects.postgresql import JSONB  # 为对话引用及调用轨迹保存可查询的结构化快照。
from pgvector.sqlalchemy import Vector  # 使用真正的 pgvector 向量类型而非 JSON 伪向量。
from sqlalchemy.orm import Mapped, mapped_column, relationship  # 使用 SQLAlchemy 2 类型化映射及双向关联。
from app.db import Base  # 共享全部模型的元数据基类。


class User(Base):  # 只存储认证所需的用户数据。
    __tablename__ = "users"  # 与迁移中的表名保持一致。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 为用户分配内部主键。
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)  # 保证登录名唯一。
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)  # 只保存密码哈希。
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="admin")  # 预留角色扩展字段。
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)  # 允许未来停用账号。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 记录账号建立时刻。


class RevokedSession(Base):  # 持久保存已退出但尚未到期的会话标识。
    __tablename__ = "revoked_sessions"  # 单独管理会话撤销记录。
    session_id: Mapped[str] = mapped_column(String(80), primary_key=True)  # 仅保存随机会话标识而非 cookie。
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)  # 将撤销记录归属用户。
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # 记录撤销有效期供未来清理。


class ImportBatch(Base):  # 每次导入都建立与旧数据隔离的不可变批次。
    __tablename__ = "import_batches"  # 独立保存批次元数据。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 批次唯一编号。
    name: Mapped[str] = mapped_column(String(120), nullable=False)  # 运营填写的批次名称。
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)  # 库存快照所属营业日。
    rule_version: Mapped[str] = mapped_column(String(32), nullable=False)  # 保留计算规则的版本快照。
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # 只提交完整的已导入批次。
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 记录导入时刻。
    imported_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)  # 记录实际操作人。


class CurrentBatch(Base):  # 单行指针保证同一时刻只有一个当前批次。
    __tablename__ = "current_batch"  # 与历史批次数据分开存放。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 固定主键 1 是并发切换的锁目标。
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)  # 指向完整导入的批次。


class Supplier(Base):  # 供应商按批次存储以避免新导入修改旧交期。
    __tablename__ = "suppliers"  # 单批次供应商表。
    __table_args__ = (UniqueConstraint("batch_id", "supplier_code"), CheckConstraint("lead_time_days > 0"))  # 供应商交期必须为正整数。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 内部记录编号。
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)  # 锁定记录所属批次。
    supplier_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 输入文件中的供应商编号。
    supplier_name: Mapped[str] = mapped_column(String(200), nullable=False)  # 输入文件中的供应商名称。
    lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)  # 自然日交期。


class SKU(Base):  # SKU 身份和销售状态按批次保留。
    __tablename__ = "skus"  # 单批次 SKU 表。
    __table_args__ = (UniqueConstraint("batch_id", "sku_code"), ForeignKeyConstraint(["batch_id", "supplier_code"], ["suppliers.batch_id", "suppliers.supplier_code"]))  # 防止跨批次供应商引用。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 内部记录编号。
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)  # 归属当前导入批次。
    sku_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 批次内 SKU 唯一编号。
    style_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 款式编号。
    style_name: Mapped[str] = mapped_column(String(200), nullable=False)  # 款式名称。
    color: Mapped[str] = mapped_column(String(80), nullable=False)  # 颜色。
    size: Mapped[str] = mapped_column(String(80), nullable=False)  # 尺码。
    supplier_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 同批次供应商引用。
    sale_status: Mapped[str] = mapped_column(String(32), nullable=False)  # 原始销售状态。
    start_sale_date: Mapped[date | None] = mapped_column(Date, nullable=True)  # 旧批次未知，新表头逐 SKU 记录真实开始在售日。


class DailySale(Base):  # 只保存上传的销售日，不给缺行补零。
    __tablename__ = "daily_sales"  # 按天保存原始销售记录。
    __table_args__ = (UniqueConstraint("batch_id", "sku_code", "sale_date"), ForeignKeyConstraint(["batch_id", "sku_code"], ["skus.batch_id", "skus.sku_code"]), CheckConstraint("sold_units >= 0"))  # 保证唯一、同批次关联与非负销量。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 内部记录编号。
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)  # 隔离不同批次销售。
    sku_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 所属 SKU 编号。
    sale_date: Mapped[date] = mapped_column(Date, nullable=False)  # 销售自然日。
    sold_units: Mapped[int] = mapped_column(Integer, nullable=False)  # 显式零销量也保存。
    stockout: Mapped[bool] = mapped_column(Boolean, nullable=False)  # 该日是否断货。


class Inventory(Base):  # 库存缺行保持真正缺失而不是零。
    __tablename__ = "inventory"  # 按批次保存库存快照。
    __table_args__ = (UniqueConstraint("batch_id", "sku_code"), ForeignKeyConstraint(["batch_id", "sku_code"], ["skus.batch_id", "skus.sku_code"]), CheckConstraint("available_units >= 0"))  # 同批次最多一行库存。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 内部记录编号。
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)  # 保持历史库存不变。
    sku_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 所属 SKU 编号。
    available_units: Mapped[int] = mapped_column(Integer, nullable=False)  # 显式零库存仍是一行记录。


class InTransit(Base):  # 在途逐笔保存，不合并旧批次记录。
    __tablename__ = "in_transit"  # 单批次在途表。
    __table_args__ = (UniqueConstraint("batch_id", "transit_id"), ForeignKeyConstraint(["batch_id", "sku_code"], ["skus.batch_id", "skus.sku_code"]), CheckConstraint("units > 0"))  # 在途 ID 唯一且数量为正。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 内部记录编号。
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)  # 归属当前批次。
    transit_id: Mapped[str] = mapped_column(String(80), nullable=False)  # 逐笔唯一业务编号。
    sku_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 所属 SKU 编号。
    units: Mapped[int] = mapped_column(Integer, nullable=False)  # 在途正整数数量。
    expected_arrival_date: Mapped[date | None] = mapped_column(Date, nullable=True)  # 未知日期以空值保留。
    transit_status: Mapped[str] = mapped_column(String(20), nullable=False)  # 当前仅支持 confirmed。


class Review(Base):  # 复核历史只追加记录，不回写库存或旧复核。
    __tablename__ = "reviews"  # 独立保存人工决策证据。
    __table_args__ = (ForeignKeyConstraint(["batch_id", "sku_code"], ["skus.batch_id", "skus.sku_code"]), UniqueConstraint("operator_id", "idempotency_key"), CheckConstraint("original_units IS NULL OR original_units >= 0"), CheckConstraint("final_units IS NULL OR final_units >= 0"), CheckConstraint("action IN ('confirm', 'adjust', 'needs_data')"))  # 批次隔离、同一操作人防重复与数据范围由数据库兜底。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 每次主动复核有独立主键。
    batch_id: Mapped[int] = mapped_column(Integer, nullable=False)  # 与 SKU 共同构成所属批次身份。
    sku_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 保留复核时的业务编号。
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # 区分接受、修改和待补数据。
    original_units: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 无自动建议时保持真正空值。
    final_units: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 核查备注不伪造最终量。
    reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)  # 保存修改原因或核查备注。
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)  # 审计真实登录操作者。
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)  # 唯一键识别意外双击。
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)  # 同一键不同请求必须拒绝而非误复用。
    rule_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)  # 固化本次规则版本和参数。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 使用带时区时间保留决策顺序。


class Document(Base):  # 资料登记信息与原文版本独立于将来的检索分片。
    __tablename__ = "documents"  # 资料元数据由数据库持久保存。
    __table_args__ = (CheckConstraint("text_version >= 1"), CheckConstraint("active_index_version IS NULL OR active_index_version >= 1"), CheckConstraint("index_status IN ('unbuilt', 'pending_rebuild', 'queued', 'building', 'failed', 'updated')"))  # 保证版本与状态处于可解释范围。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 外部接口只使用数据库编号，不解释为文件名。
    category: Mapped[str] = mapped_column(String(40), nullable=False)  # 新资料默认通用，保留已有资料的原类别。
    title: Mapped[str] = mapped_column(String(120), nullable=False)  # 展示资料标题，不当作磁盘路径。
    file_name: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)  # 文件名由服务器随机生成并由读写层再次校验。
    content: Mapped[str] = mapped_column(Text, nullable=False)  # 数据库保留已提交的 Markdown 原文，便于故障恢复与版本对应。
    text_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # 每次正文变化递增版本。
    active_index_version: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 只有后续任务验证完成才能激活索引版本。
    index_status: Mapped[str] = mapped_column(String(24), nullable=False, default="unbuilt")  # 新资料尚无索引，编辑后进入待重建。
    index_error: Mapped[str | None] = mapped_column(Text, nullable=True)  # 供后续重建失败时提供明确原因。
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 记录最近正文变更时间。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 记录资料首次登记时间。


class IndexBuild(Base):  # 每次重建有独立任务记录以供进度和错误查询。
    __tablename__ = "index_builds"  # 不把重建结果误写进单篇资料的文本版本。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 任务主键供状态接口查询。
    status: Mapped[str] = mapped_column(String(24), nullable=False)  # building、updated 或 failed。
    error: Mapped[str | None] = mapped_column(Text, nullable=True)  # 只保存经过脱敏的失败类别。
    document_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 记录本次快照包含的资料数。
    completed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 已向量化完成的资料数。
    snapshot: Mapped[list] = mapped_column(JSON, nullable=False)  # 锁内记录资料 ID 与正文版本，防止排队期间发生编辑。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 任务提交时刻。
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 完成或失败时刻。


class DocumentChunk(Base):  # 保存每个正文版本可引用的实际分片。
    __tablename__ = "document_chunks"  # 构建候选版本时绝不覆盖已激活分片。
    __table_args__ = (UniqueConstraint("document_id", "text_version", "position"), CheckConstraint("text_version >= 1"), CheckConstraint("position >= 1"))  # 同一资料版本的位置必须唯一。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 分片独立编号便于排序去重。
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)  # 引用真实登记的资料。
    text_version: Mapped[int] = mapped_column(Integer, nullable=False)  # 记录嵌入时的实际正文版本。
    position: Mapped[int] = mapped_column(Integer, nullable=False)  # 按原文顺序编号的段落位置。
    heading: Mapped[str] = mapped_column(Text, nullable=False)  # 保存最近的 Markdown 标题。
    content: Mapped[str] = mapped_column(Text, nullable=False)  # 返回真实原文片段而非生成的引用。
    embedding: Mapped[list[float]] = mapped_column(Vector(1024), nullable=False)  # 固定维度由迁移声明，变更模型维度须迁移。


class AIRun(Base):  # 每次模型请求单独保存诊断快照，避免覆盖历史记录。
    __tablename__ = "ai_runs"  # 工程诊断按请求编号检索独立调用记录。
    __table_args__ = (ForeignKeyConstraint(["batch_id", "sku_code"], ["skus.batch_id", "skus.sku_code"]), UniqueConstraint("request_id", "batch_id", "sku_code"), CheckConstraint("status IN ('generating', 'completed', 'failed', 'interrupted')"), CheckConstraint("latency_ms IS NULL OR latency_ms >= 0"), CheckConstraint("input_tokens IS NULL OR input_tokens >= 0"), CheckConstraint("output_tokens IS NULL OR output_tokens >= 0"), Index("ix_ai_runs_created_at_request_id", "created_at", "request_id"), Index("ix_ai_runs_batch_sku_created_at", "batch_id", "sku_code", "created_at"))  # 限定同批次 SKU、状态及非负诊断量，并支持分页和按会话查询。
    request_id: Mapped[str] = mapped_column(String(80), primary_key=True)  # 以服务端生成的请求编号作为诊断主键。
    batch_id: Mapped[int] = mapped_column(Integer, nullable=False)  # 与 SKU 编号一同锚定导入快照。
    sku_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 诊断记录不得关联其他批次的同名 SKU。
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)  # 记录发起调用的真实登录用户。
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="generating")  # 失败和中断不可误记为完成。
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)  # 失败发生在模型调用前时保持空值。
    tool_trace: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # 保存工具执行顺序与脱敏后的结果摘要。
    search_hits: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # 保留本轮实际检索命中的片段快照。
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 完成时记录调用耗时毫秒数。
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 无模型用量时不伪造输入 token。
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 无模型用量时不伪造输出 token。
    error: Mapped[str | None] = mapped_column(Text, nullable=True)  # 仅保存脱敏后的错误摘要，不写入密钥。
    rule_version: Mapped[str | None] = mapped_column(String(32), nullable=True)  # 保留调用时的计算规则版本。
    index_version: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # 按资料 ID 保存实际检索版本，无引用时为空映射。
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 保留当次使用的提示词版本。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 记录请求开始时刻。
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 记录成功、失败或中断时刻。
    message: Mapped["ChatMessage | None"] = relationship(back_populates="ai_run", uselist=False)  # 一次调用最多对应一条问答消息。


class ChatMessage(Base):  # 每轮问答独立追加，历史回答和引用均不受索引重建影响。
    __tablename__ = "chat_messages"  # 会话由批次和 SKU 共同定位，不复用其他批次消息。
    __table_args__ = (ForeignKeyConstraint(["batch_id", "sku_code"], ["skus.batch_id", "skus.sku_code"]), ForeignKeyConstraint(["request_id", "batch_id", "sku_code"], ["ai_runs.request_id", "ai_runs.batch_id", "ai_runs.sku_code"]), UniqueConstraint("request_id"), CheckConstraint("status IN ('generating', 'completed', 'failed', 'interrupted')"), Index("ix_chat_messages_batch_sku_created_at_id", "batch_id", "sku_code", "created_at", "id"))  # 防止跨批次关联、重复调用消息和不确定的分页顺序。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 给每一轮问答分配不可复用的消息主键。
    batch_id: Mapped[int] = mapped_column(Integer, nullable=False)  # 与 SKU 编号共同构成会话键。
    sku_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 同名 SKU 在不同批次独立记录。
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)  # 记录提问时的登录用户。
    request_id: Mapped[str | None] = mapped_column(String(80), nullable=True)  # 与批次及 SKU 一并关联诊断请求，允许调用前的消息暂未关联。
    question: Mapped[str] = mapped_column(Text, nullable=False)  # 保存用户提交的完整原始问题。
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)  # 生成中或失败时不冒充完整回答。
    references: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # 固定回答时的真实引用文本及文档版本快照。
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="generating")  # 区分生成中、完成、失败及客户端中断。
    rule_version: Mapped[str | None] = mapped_column(String(32), nullable=True)  # 回看历史时展示当轮规则版本。
    index_version: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # 历史消息按资料 ID 固定引用时实际生效的索引版本。
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 回看历史时展示当轮提示词版本。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 时间分页与创建顺序使用时区时间。
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 成功或失败后固定结束时间。
    ai_run: Mapped["AIRun | None"] = relationship(back_populates="message")  # 从消息追溯请求诊断但不修改历史问答。


class EvaluationRun(Base):  # 一次手动评测独立于运营对话和单次 AI 调用。
    __tablename__ = "evaluation_runs"  # 保存可跨进程查询的评测运行。
    __table_args__ = (CheckConstraint("status IN ('running', 'completed', 'failed')"), Index("ix_evaluation_runs_created_id", "created_at", "id"))  # 限定终态并支持稳定分页。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 数据库生成运行编号。
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"), nullable=False)  # 固定开始时的批次，不随当前指针切换。
    started_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)  # 记录触发评测的管理员。
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # 区分运行中和最终状态。
    error: Mapped[str | None] = mapped_column(Text, nullable=True)  # 仅保存受控故障摘要。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))  # 作为历史排序依据。
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # 进程退出后供新请求识别过期任务。
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 终态的实际时间。


class EvaluationCase(Base):  # 固化每例输入、客观检查和人工复核记录。
    __tablename__ = "evaluation_cases"  # 不与运营会话消息共用存储。
    __table_args__ = (UniqueConstraint("run_id", "case_id"), CheckConstraint("status IN ('pending', 'passed', 'failed', 'timeout')"), CheckConstraint("latency_ms IS NULL OR latency_ms >= 0"), Index("ix_evaluation_cases_run_id", "run_id", "id"))  # 固定用例键和运行内查询次序。
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # 人工复核定位单条结果。
    run_id: Mapped[int] = mapped_column(ForeignKey("evaluation_runs.id"), nullable=False)  # 将用例归于唯一评测运行。
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)  # 固定问题组中的稳定编号。
    batch_id: Mapped[int] = mapped_column(Integer, nullable=False)  # 保存本次问答对应的批次。
    sku_code: Mapped[str] = mapped_column(String(80), nullable=False)  # 保存本次问答对应的 SKU。
    question: Mapped[str] = mapped_column(Text, nullable=False)  # 保存实际发给工作流的问题。
    expected_checks: Mapped[dict] = mapped_column(JSONB, nullable=False)  # 保存当次可复算的客观预期。
    checks: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # 各项通过或失败及其证据。
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)  # 保留实际输出，失败时状态区分不完整文本。
    references: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # 原样保存真实输出的引用快照。
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # 超时和服务失败均不能通过。
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 逐例真实耗时。
    error: Mapped[str | None] = mapped_column(Text, nullable=True)  # 只保存脱敏的故障说明。
    ai_request_id: Mapped[str | None] = mapped_column(ForeignKey("ai_runs.request_id"), nullable=True)  # 关联独立诊断而不创建运营消息。
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)  # 保存当次模型标识。
    rule_version: Mapped[str | None] = mapped_column(String(32), nullable=True)  # 保存当次真实规则版本。
    index_version: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # 引用按文档固化索引版本。
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 保留提示词版本便于比较。
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)  # 失败用例可记录人工核查人。
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)  # 人工结论不改变自动判定。
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 固定人工核查时刻。
