import json  # 将只读工具结果作为标准 MCP 文本返回。
import logging  # 在标准错误输出记录请求 ID 与脱敏后的失败类型。
import os  # 从本地受保护文件读取会话票据。
import stat  # 禁止软链接及其他用户可读取的票据文件。
from uuid import uuid4  # 为每次工具发现和调用生成独立追踪编号。
import anyio  # 将同步数据库查询移至工作线程。
from jsonschema import ValidationError, validate  # 用公布的工具模式验证真实输入。
from mcp import types  # 使用官方协议定义工具及错误结果。
from mcp.server import Server  # 注册只有三个只读工具的本地 MCP 服务。
from mcp.server.stdio import stdio_server  # 以标准输入输出与本地客户端通信。
from sqlalchemy import select, func  # 复用业务筛选条件统计历史记录。
from app.config import get_settings  # 保持与 HTTP 服务相同的数据库和会话配置。
from app.db import SessionLocal  # 每次调用创建独立数据库会话。
from app.models import ImportBatch, SKU, Review  # 检查批次与 SKU 的复合归属。
from app.reviews import review_data, review_filter  # 与 HTTP 历史接口共享查询和序列化。
from app.search import VolcEmbeddings, retrieve  # 与 HTTP 检索共享激活索引与故障语义。
from app.security import read_session_token, session_user  # 与 HTTP 共用验签、撤销和账号状态。
from app.sku_decisions import load_decisions  # 与 HTTP 详情共用风险计算和复核摘要。


logger = logging.getLogger(__name__)  # 日志只写入标准错误输出，绝不污染 MCP 标准输出。
INSTRUCTIONS = "仅供已登录的本地客户端读取批次 SKU 明细、复核历史和已激活政策资料；不提供写入工具。"  # 告知客户端此入口的只读边界。
SKU_SCHEMA = {"type": "object", "properties": {"batch_id": {"type": "integer", "minimum": 1}, "sku_code": {"type": "string", "minLength": 1, "maxLength": 80}}, "required": ["batch_id", "sku_code"], "additionalProperties": False}  # 路径参数必须明确指定同一批次的 SKU。
REVIEWS_SCHEMA = {"type": "object", "properties": {**SKU_SCHEMA["properties"], "page": {"type": "integer", "minimum": 1}, "page_size": {"type": "integer", "minimum": 1, "maximum": 100}}, "required": ["batch_id", "sku_code"], "additionalProperties": False}  # 与 HTTP 历史查询使用同样的分页上限。
SEARCH_SCHEMA = {"type": "object", "properties": {"q": {"type": "string", "minLength": 2, "maxLength": 200}}, "required": ["q"], "additionalProperties": False}  # 与 HTTP 资料检索使用同样的查询长度限制。
TOOLS = [  # 只暴露白名单内的三个只读业务入口。
    types.Tool(name="sku_detail", description="读取指定批次 SKU 的风险计算明细和完整复核摘要。", inputSchema=SKU_SCHEMA, annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)),  # 不接受写入或隐式当前批次。
    types.Tool(name="review_history", description="分页读取指定批次 SKU 的人工复核历史。", inputSchema=REVIEWS_SCHEMA, annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)),  # 复用 HTTP 历史查询的排序与字段。
    types.Tool(name="policy_search", description="检索当前已激活版本的政策资料片段及来源。", inputSchema=SEARCH_SCHEMA, annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)),  # 故障状态和空命中不伪装成正常结果。
]  # 工具列表没有复核、资料编辑或采购写操作。
SCHEMAS = {tool.name: tool.inputSchema for tool in TOOLS}  # 服务端执行时再次核对工具名和参数。


def load_token(path: str) -> str:  # 只从本地受控文件取得现有 HTTP 登录会话。
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))  # 拒绝检查和打开之间被替换成软链接。
    try:  # 使用实际打开文件的元信息而非路径的旧状态。
        info = os.fstat(descriptor)  # 核对文件属主、权限和常规文件类型。
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:  # 文件只允许当前用户读取。
            raise ValueError("MCP 会话文件必须是当前用户拥有的 0600 常规文件")  # 拒绝权限不安全的凭据。
        with os.fdopen(descriptor, encoding="utf-8") as stream:  # 只在启动时读取一次票据。
            descriptor = -1  # 文件句柄所有权交给上下文管理器。
            token = stream.read(8193).strip()  # 限制文件体积避免意外加载大型内容。
    finally:  # 打开或校验失败也不泄漏文件句柄。
        if descriptor != -1:  # 只关闭仍由函数负责管理的句柄。
            os.close(descriptor)  # 释放不符合安全条件的文件。
    if not token or len(token) > 8192:  # 空文件和过长输入都不构成有效会话。
        raise ValueError("MCP 会话文件为空或过大")  # 不打印票据原文。
    return token  # 票据只留在服务进程内存。


def authorized_db(token: str, db) -> bool:  # 与 HTTP 的 require_user 共享完整身份验证逻辑。
    return session_user(db, read_session_token(token)) is not None  # 每次工具列表或调用重新验证有效主体。


def target(db, batch_id: int, sku_code: str) -> tuple[ImportBatch, SKU] | None:  # 先按批次再按复合业务键检索目标。
    batch = db.get(ImportBatch, batch_id)  # 不使用当前批次指针隐式替换目标。
    if batch is None:  # 目标批次不存在时不泄漏其他信息。
        return None  # 与 HTTP 返回的 404 语义一致。
    sku = db.scalar(select(SKU).where(SKU.batch_id == batch_id, SKU.sku_code == sku_code))  # 限制 SKU 必须属于指定批次。
    return (batch, sku) if sku is not None else None  # 错误批次的同名 SKU 仍拒绝。


def execute(name: str, arguments: dict, token: str, request_id: str, provider: object | None = None) -> dict:  # 将一轮调用限制为认证后的单次只读事务。
    with SessionLocal() as db:  # 会话结束自动回滚未提交事务并释放连接。
        if not authorized_db(token, db):  # 即使客户端已经发现工具，撤销后仍不能调用。
            raise PermissionError("请先登录")  # 不区分票据伪造、过期、账号停用或退出。
        if not isinstance(name, str) or name not in SCHEMAS:  # 任何未公布的工具名均无执行路径。
            raise ValueError("未知工具")  # 不进行动态函数调用。
        try:  # 按官方公布的输入模式拒绝类型、额外字段和超长参数。
            validate(instance=arguments, schema=SCHEMAS[name])  # JSON Schema 的 integer 不接受布尔值。
        except ValidationError:  # 不将恶意原始参数或校验消息写入日志与结果。
            raise ValueError("请求参数不合法") from None  # 统一使用安全拒绝文本。
        if name == "policy_search":  # 资料来源是全局已激活索引，不接受批次或文件路径参数。
            settings = get_settings()  # 与 HTTP 查询保持相同的向量维度和服务配置。
            data = retrieve(db, arguments["q"], provider if provider is not None else VolcEmbeddings(settings), settings.embedding_dimensions)  # 只复用实际的混合检索算法。
        else:  # SKU 及历史必须先校验同一批次的资源归属。
            found = target(db, arguments["batch_id"], arguments["sku_code"])  # 不以单独的 SKU 编号查找历史。
            if found is None:  # 批次不存在或 SKU 不属于该批次统一拒绝。
                raise LookupError("批次或 SKU 不存在")  # 不泄漏同名 SKU 是否在别的批次。
            batch, sku = found  # 校验通过后才能取得真实业务对象。
            if batch.rule_version != "5":
                raise ValueError("旧版补货批次已停用，请导入现行规则数据")  # 历史工具与明细工具统一拒绝旧版。
            if name == "sku_detail":  # 精确复用 HTTP 详情的业务计算函数。
                data = load_decisions(db, batch, [sku])[0][0]  # 返回相同的风险、证据和复核字段。
            else:  # 历史接口沿用 HTTP 的筛选、排序和分页口径。
                page = arguments.get("page", 1)  # 未提供页码时采用 HTTP 默认第一页。
                page_size = arguments.get("page_size", 20)  # 未提供大小时采用 HTTP 默认二十条。
                query = review_filter(batch.id, sku.sku_code, None, None, None)  # 只取已确认归属的批次 SKU。
                total = db.scalar(select(func.count()).select_from(query.subquery()))  # 总数不受分页影响。
                rows = db.scalars(query.order_by(Review.created_at.desc(), Review.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()  # 与 HTTP 同序。
                return {"data": {"items": [review_data(row) for row in rows]}, "meta": {"request_id": request_id, "page": page, "page_size": page_size, "total": total}}  # 保留 HTTP 分页形状。
        return {"data": data, "meta": {"request_id": request_id}}  # 明细和检索保留 HTTP 成功响应形状。


def create_server(token: str, provider: object | None = None) -> Server:  # 为本地进程和自动化客户端提供相同的 MCP 注册方式。
    server = Server("replenishment-readonly", instructions=INSTRUCTIONS)  # 每次启动独立的协议会话。
    @server.list_tools()  # 未授权主体不能通过协议发现业务工具。
    async def list_tools() -> list[types.Tool]:  # 列表请求也要实时验证签名和撤销状态。
        request_id = uuid4().hex  # 为列表读取提供可关联的错误日志编号。
        try:  # 数据库或认证错误不能泄漏凭据和查询细节。
            with SessionLocal() as db:  # 列表检查不会留存事务。
                if not authorized_db(token, db):  # 不允许匿名客户端绕过登录发现业务工具。
                    raise PermissionError("请先登录")  # 统一拒绝无效会话。
            return TOOLS  # 只有三个已标注只读的工具。
        except PermissionError:  # 拒绝时仅记录类型和请求 ID。
            logger.warning("MCP request_id=%s tool=list_tools error=UNAUTHORIZED", request_id)  # 不记录票据。
            raise ValueError(f"请先登录 (request_id={request_id})") from None  # MCP 协议错误携带可追踪标识。
        except Exception:  # 数据库故障与内部错误均不能透露连接信息。
            logger.error("MCP request_id=%s tool=list_tools error=INTERNAL", request_id)  # 不记录可能包含数据库密钥的异常堆栈。
            raise ValueError(f"工具列表不可用 (request_id={request_id})") from None  # 不返回伪造的空权限列表。
    @server.call_tool(validate_input=False)  # 自行验证以避免 SDK 将攻击参数原样回显到错误结果。
    async def call_tool(name: str, arguments: dict) -> types.CallToolResult:  # 每次调用生成独立的审计请求 ID。
        request_id = uuid4().hex  # 成功数据和失败日志使用同一个编号。
        safe_name = name if isinstance(name, str) and name in SCHEMAS else "unknown"  # 未知名称不能通过日志插入任意文本。
        try:  # 同步 ORM 和向量服务在工作线程运行，避免阻塞协议事件循环。
            result = await anyio.to_thread.run_sync(execute, name, arguments, token, request_id, provider)  # 业务层负责鉴权和参数白名单。
            return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False, default=str))], structuredContent=result)  # 同时支持标准文本和结构化客户端。
        except (PermissionError, LookupError, ValueError) as error:  # 仅允许受控业务异常跨越协议边界。
            code = {PermissionError: "UNAUTHORIZED", LookupError: "NOT_FOUND", ValueError: "INVALID_REQUEST"}[type(error)]  # 稳定分类便于排查。
            logger.warning("MCP request_id=%s tool=%s error=%s", request_id, safe_name, code)  # 不记录用户输入。
            return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps({"error": {"code": code, "message": str(error)}, "request_id": request_id}, ensure_ascii=False))], isError=True)  # MCP 业务错误不伪装成正常数据。
        except Exception:  # 非预期异常不允许泄漏连接地址、SQL 或模型密钥。
            logger.error("MCP request_id=%s tool=%s error=INTERNAL", request_id, safe_name)  # 错误流仅包含分类与追踪 ID。
            return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps({"error": {"code": "INTERNAL", "message": "只读查询失败"}, "request_id": request_id}, ensure_ascii=False))], isError=True)  # 给客户端真实失败而不是伪造命中。
    return server  # 客户端只需实现标准 MCP 初始化、发现和调用。


async def main() -> None:  # 以本地进程模式提供可直接连接的协议入口。
    get_settings()  # 启动时校验数据库地址和签名密钥。
    path = os.environ.get("APP_MCP_SESSION_FILE")  # 只接受本地配置的会话票据文件路径。
    if not path:  # 未配置凭据时拒绝启动而非提供匿名业务查询。
        raise ValueError("请设置 APP_MCP_SESSION_FILE")  # 不在标准输出写非协议文本。
    token = load_token(path)  # 严格检查票据文件权限并读取当前会话。
    async with stdio_server() as (read_stream, write_stream):  # 标准输出只写 MCP 协议消息。
        server = create_server(token)  # 每次调用仍实时验证已读取票据的有效状态。
        await server.run(read_stream, write_stream, server.create_initialization_options())  # 支持标准客户端工具发现和调用。


if __name__ == "__main__":  # 通过 python -m app.mcp_server 启动本地服务。
    anyio.run(main)  # 事件循环负责 stdio 会话生命周期。
