// 第一步：把服务端响应约束集中起来，页面只处理明确的数据或错误。
export interface ApiUser { // 登录和会话恢复共用这一结构。
  id: number // 后端分配的账号编号。
  username: string // 顶部显示当前登录账号。
  role: string // 保留服务端角色而不在前端推断权限。
  csrf_token: string // 只在内存中保存写请求防伪信息。
} // 结束身份结构。
export interface ApiIssue { file: string; row: number; field: string; code: string; message: string } // 服务端报告的文件、物理行和字段定位。
export class ApiError extends Error { // 统一携带响应状态与请求编号便于定位。
  constructor(public status: number, public code: string, message: string, public requestId: string | null, public details: ApiIssue[] = []) { // 导入失败也保留后端逐行错误。
    super(message) // 复用原生错误消息。
    this.name = 'ApiError' // 方便诊断工具辨认异常来源。
  } // 结束错误构造。
} // 结束 API 错误结构。
type Envelope<T> = { data?: T; meta?: { request_id?: string; page?: number; page_size?: number; total?: number }; error?: { code?: string; message?: string; details?: ApiIssue[] }; request_id?: string } // 同时描述成功、分页和错误封装。
let csrfToken: string | null = null // 防伪值不放进浏览器持久存储。
let unauthorized: (() => void) | null = null // 由应用入口注入会话失效处理，避免请求层依赖路由。
export function setCsrfToken(token: string | null): void { csrfToken = token } // 登录、恢复和退出时更新内存快照。
export function onUnauthorized(callback: () => void): void { unauthorized = callback } // 仅受保护接口的 401 触发统一返回登录。
export async function apiRequest<T>(path: string, options: RequestInit = {}, timeoutMs = 10000): Promise<T> { // 统一请求超时、cookie、CSRF 与请求编号。
  return (await requestEnvelope<T>(path, options, timeoutMs)).data // 普通页面只需解封后的业务数据。
} // 结束普通请求入口。
export async function apiFileRequest(path: string, timeoutMs = 30000): Promise<{ blob: Blob; filename: string }> { // 导出使用真实文件响应，不能套用 JSON 解封。
  const controller = new AbortController() // 大文件下载单独设置超时并在超时后停止读取。
  const timer = setTimeout(() => controller.abort(), timeoutMs) // 下载完成后清理计时器。
  try { // 与普通请求一样携带同源会话并识别未授权。
    const response = await fetch(path, { credentials: 'same-origin', signal: controller.signal }) // 只请求同源地址，不泄漏 cookie。
    if (!response.ok) { // 错误正文是 JSON 而不是可下载的 CSV。
      const body = await response.json().catch(() => null) as Envelope<never> | null // 服务器或代理的非 JSON 错误也有兜底说明。
      if (response.status === 401) unauthorized?.() // 会话过期执行统一登录恢复流程。
      const code = body?.error?.code ?? 'HTTP_ERROR' // 保留后端错误分类。
      const message = response.status === 403 ? '权限不足，无法执行此操作' : body?.error?.message ?? '导出失败，请稍后重试' // 明确失败原因。
      throw new ApiError(response.status, code, message, response.headers.get('X-Request-ID') ?? body?.request_id ?? null) // 不将错误正文保存为文件。
    } // 结束错误分支。
    if (!response.headers.get('Content-Type')?.toLowerCase().includes('text/csv')) throw new ApiError(response.status, 'INVALID_RESPONSE', '导出响应不是 CSV 文件，请重试', response.headers.get('X-Request-ID')) // 拒绝代理返回的 HTML 假成功。
    const blob = await response.blob() // 完整收到服务器返回的文件后才创建下载链接。
    if (!blob.size) throw new ApiError(response.status, 'EMPTY_FILE', '导出文件为空，请重试', response.headers.get('X-Request-ID')) // 即使 HTTP 成功也不能下载空文件。
    const disposition = response.headers.get('Content-Disposition') ?? '' // 下载名来自服务端附件头。
    const filename = disposition.match(/filename="?([\w.-]+)"?/i)?.[1] ?? 'review-results.csv' // 仅接受安全的 ASCII 文件名，避免路径和注入。
    return { blob, filename } // 文件和安全名称交由页面触发浏览器保存。
  } catch (error) { // 网络错误与超时同样要反馈给用户。
    if (error instanceof ApiError) throw error // 已识别的 HTTP 错误保留后端信息。
    if (controller.signal.aborted) throw new ApiError(0, 'TIMEOUT', '导出超时，请重试', null) // 超时不伪装成功。
    throw new ApiError(0, 'NETWORK_ERROR', '服务不可用，导出失败，请检查连接后重试', null) // 断网时允许重试。
  } finally { clearTimeout(timer) } // 无论成功失败均清理下载超时器。
} // 结束文件请求入口。
export async function apiBinaryRequest(path: string, expectedType: string): Promise<{ blob: Blob; filename: string }> { // 下载 Excel 模板时校验内容，拒绝保存代理错误页。
  const response = await fetch(path, { credentials: 'same-origin' }) // 模板通过登录会话请求。
  if (!response.ok) { // 非成功响应复用业务错误类别。
    const body = await response.json().catch(() => null) as Envelope<never> | null // 代理 HTML 错误也能退化成明确提示。
    if (response.status === 401) unauthorized?.() // 会话过期进入登录流程。
    throw new ApiError(response.status, body?.error?.code ?? 'HTTP_ERROR', body?.error?.message ?? '模板下载失败，请重试', response.headers.get('X-Request-ID') ?? body?.request_id ?? null) // 不把错误保存为工作簿。
  } // 结束错误路径。
  if (!response.headers.get('Content-Type')?.toLowerCase().includes(expectedType)) throw new ApiError(response.status, 'INVALID_RESPONSE', '模板响应不是 Excel 工作簿，请重试', response.headers.get('X-Request-ID')) // 校验真实二进制类型。
  const blob = await response.blob() // 只保存完整收到的工作簿。
  if (!blob.size) throw new ApiError(response.status, 'EMPTY_FILE', '模板文件为空，请重试', response.headers.get('X-Request-ID')) // 拒绝空文件。
  const disposition = response.headers.get('Content-Disposition') ?? '' // 服务器提供安全的下载名。
  const filename = disposition.match(/filename="?([\w.-]+)"?/i)?.[1] ?? 'replenishment-template.xlsx' // 仅接受安全 ASCII 名称。
  return { blob, filename } // 浏览器发起用户明确请求的下载。
} // 结束工作簿下载。
export async function apiPageRequest<T>(path: string): Promise<{ data: T; total: number }> { // 列表同时读取服务端筛选后的总数。
  const result = await requestEnvelope<T>(path, {}, 10000) // 分页也走相同的认证和错误处理。
  if (!Number.isInteger(result.meta?.total) || (result.meta?.total ?? -1) < 0) throw new ApiError(200, 'INVALID_RESPONSE', '列表分页信息不正确，请重试', result.meta?.request_id ?? null) // 不把缺失的总数误当零。
  return { data: result.data, total: result.meta!.total! } // 仅暴露分页控件所需的服务端总数。
} // 结束分页请求入口。
async function requestEnvelope<T>(path: string, options: RequestInit, timeoutMs: number): Promise<{ data: T; meta?: Envelope<T>['meta'] }> { // 统一处理响应封装。
  const controller = new AbortController() // 单次调用独立管理超时。
  const timer = setTimeout(() => controller.abort(), timeoutMs) // 超过时限便中止网络请求。
  const method = (options.method ?? 'GET').toUpperCase() // 只读请求默认 GET。
  const headers = new Headers(options.headers) // 合并调用方传入的请求头。
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json') // JSON 请求声明格式，上传则由浏览器生成边界。
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && path !== '/api/auth/login') { // 登录前没有 CSRF，其余写请求必须具备会话令牌。
    if (!csrfToken) throw new ApiError(0, 'CSRF_MISSING', '会话验证失败，请重新登录', null) // 本地缺失令牌时不发出无效写请求。
    headers.set('X-CSRF-Token', csrfToken) // 由后端进一步验证令牌与 cookie 绑定关系。
  } // 结束写请求防伪设置。
  try { // 网络失败、服务器错误和成功响应从同一出口返回。
    const response = await fetch(path, { ...options, method, headers, credentials: 'same-origin', signal: controller.signal }) // 同源代理让浏览器自动发送 HttpOnly cookie 与 Origin。
    const body = await response.json().catch(() => null) as Envelope<T> | null // 服务不可用或非 JSON 响应也可给出明确提示。
    const requestId = response.headers.get('X-Request-ID') ?? body?.request_id ?? body?.meta?.request_id ?? null // 优先读取响应头的服务端请求编号。
    if (!response.ok) { // 错误响应不能当作业务数据使用。
      if (response.status === 401 && path !== '/api/auth/login') unauthorized?.() // 无效凭据属于登录页面处理，不清空正在登录的状态。
      const code = body?.error?.code ?? 'HTTP_ERROR' // 后端错误码区别权限与防伪问题。
      const message = response.status === 403 ? (code === 'CSRF_INVALID' ? '会话验证失败，请重新登录' : '权限不足，无法执行此操作') : (body?.error?.message ?? '请求失败，请稍后重试') // 403 不直接暴露服务端内部错误。
      throw new ApiError(response.status, code, message, requestId, Array.isArray(body?.error?.details) ? body.error.details : []) // 保留文件与行级定位供正式导入失败展示。
    } // 结束 HTTP 失败处理。
    if (!body || !('data' in body)) throw new ApiError(response.status, 'INVALID_RESPONSE', '服务响应格式不正确，请稍后重试', requestId) // 拒绝无数据的伪成功。
    return { data: body.data as T, meta: body.meta } // 保留原始分页元信息供列表使用。
  } catch (error) { // 区分超时和其他网络异常。
    if (error instanceof ApiError) throw error // 已分类的服务端错误不再改写。
    if (controller.signal.aborted) throw new ApiError(0, 'TIMEOUT', '请求超时，请重试', null) // 超时允许用户重新提交。
    throw new ApiError(0, 'NETWORK_ERROR', '服务不可用，请检查连接后重试', null) // 网络错误不误报为凭据错误。
  } finally { // 请求结束即回收定时器。
    clearTimeout(timer) // 防止成功后仍触发过期计时。
  } // 结束请求流程。
} // 结束统一请求函数。
export interface ChatEvent { type: 'stage' | 'delta' | 'references' | 'done' | 'error'; data: Record<string, unknown>; requestId: string } // 流事件总附带同一次请求编号。
export async function streamChat(path: string, question: string, signal: AbortSignal, receive: (event: ChatEvent) => void): Promise<void> { // 使用 POST 与会话 CSRF 读取真正的 SSE，而不是只能 GET 的 EventSource。
  if (!csrfToken) throw new ApiError(0, 'CSRF_MISSING', '会话验证失败，请重新登录', null) // 未恢复身份时不发送写请求。
  let response: Response // 保存响应以便校验内容类型及请求编号。
  try { response = await fetch(path, { method: 'POST', credentials: 'same-origin', signal, headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken }, body: JSON.stringify({ question }) }) } catch (cause) { if (signal.aborted) throw cause; throw new ApiError(0, 'NETWORK_ERROR', '连接失败，请检查网络后重试', null) } // 网络失败不冒充模型回答。
  const requestId = response.headers.get('X-Request-ID') // SSE 响应头标识该轮服务端持久消息。
  if (!response.ok) { // 流建立前的业务错误仍是普通 JSON 封装。
    const body = await response.json().catch(() => null) as Envelope<never> | null // 兼容代理的非 JSON 故障。
    if (response.status === 401) unauthorized?.() // 会话失效沿用全局认证处理。
    const code = body?.error?.code ?? 'HTTP_ERROR' // 暴露服务端分类供排查。
    throw new ApiError(response.status, code, response.status === 403 && code !== 'CSRF_INVALID' ? '权限不足，无法执行此操作' : body?.error?.message ?? '提问失败，请重试', requestId ?? body?.request_id ?? null) // 不把 HTTP 错误当 SSE。
  } // 结束 HTTP 错误处理。
  if (!response.headers.get('Content-Type')?.toLowerCase().includes('text/event-stream') || !response.body || !requestId) throw new ApiError(response.status, 'INVALID_RESPONSE', '问答流格式不正确，请重试', requestId) // HTML 代理页不能成为回答。
  const reader = response.body.getReader() // 用 UTF-8 解码跨网络分块的字符。
  const decoder = new TextDecoder() // 中文可能被拆成多个字节分片。
  let buffer = '' // 未组成完整 SSE 帧的文本留给下一块。
  let finished = false // 仅 done 表示流正常结束。
  const consume = (frame: string): void => { // 依 SSE 空行分隔帧并解析 event/data 字段。
    let name = '' // 未声明事件名的帧不当成业务事件。
    const data: string[] = [] // SSE 允许多行 data 拼接。
    for (const line of frame.split('\n')) { if (line.startsWith('event:')) name = line.slice(6).trim(); if (line.startsWith('data:')) data.push(line.slice(5).trimStart()) } // 忽略注释、心跳和未知字段。
    if (!['stage', 'delta', 'references', 'done', 'error'].includes(name)) return // 仅处理约定的五种事件。
    let payload: Record<string, unknown> // JSON 数据不执行任何来自服务端的脚本。
    try { payload = JSON.parse(data.join('\n')) as Record<string, unknown> } catch { throw new ApiError(200, 'INVALID_RESPONSE', '问答事件格式不正确，请重试', requestId) } // 损坏的数据不能算成功。
    if (!payload || typeof payload !== 'object' || Array.isArray(payload) || payload.request_id !== requestId) throw new ApiError(200, 'INVALID_RESPONSE', '问答事件归属不正确，请重试', requestId) // 不接受串入别的请求的事件。
    receive({ type: name as ChatEvent['type'], data: payload, requestId }) // 由调用方再以批次与 SKU 代际隔离显示。
    if (name === 'done' || name === 'error') finished = true // 两种终止事件均停止读取，但只有 done 可查询完整结果。
  } // 结束单帧处理。
  try { // 无论成功、断线或取消都释放底层网络读取器。
    while (!finished) { // 连续读取而不假设一次 read 对应一帧。
      const chunk = await reader.read() // 等待真实网络数据或断流。
      if (chunk.done) { buffer += decoder.decode(); break } // 非 done 的 EOF 只能进入中断分支。
      buffer = (buffer + decoder.decode(chunk.value, { stream: true })).replace(/\r\n|\r(?!$)/g, '\n') // 保留结尾的 CR 等待下一块，避免跨块 CRLF 变成两个换行。
      let boundary = buffer.indexOf('\n\n') // 一个分块可能含多帧。
      while (boundary !== -1 && !finished) { const frame = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2); consume(frame); boundary = buffer.indexOf('\n\n') } // 保留最后一个不完整帧。
    } // 结束流式读取。
    if (!finished) throw new ApiError(0, 'STREAM_INTERRUPTED', '连接中断，回答未完成，请重试', requestId) // 即使有半段文本也不冒充正式回答。
  } catch (cause) { if (signal.aborted) throw cause; if (cause instanceof ApiError) throw cause; throw new ApiError(0, 'STREAM_INTERRUPTED', '连接中断，回答未完成，请重试', requestId) } // 实际读取异常也是中断。
  finally { await reader.cancel().catch(() => undefined) } // 终止事件后主动关闭连接，不再等待服务器额外数据。
} // 结束 POST SSE 请求。
