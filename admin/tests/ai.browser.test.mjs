// 第一步：通过真实浏览器和受控后端验收 AI 助手，不调用外部模型或伪造业务算法。
import assert from 'node:assert/strict' // 校验页面、请求归属及服务端持久状态。
import { spawn } from 'node:child_process' // 使用真实 Vite 应用入口。
import { existsSync } from 'node:fs' // 缺少浏览器时明确跳过验收。
import { createServer } from 'node:http' // 只替换公开的后端 HTTP 契约。
import test from 'node:test' // 沿用现有 Node 测试运行器。
import { chromium } from 'playwright-core' // 点击、导航、刷新均在 Chrome 中执行。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 与现有浏览器测试使用同一路径。
const suite = existsSync(chrome) ? test : test.skip // 不以无浏览器的空跑冒充通过。
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) // 控制流分块和竞态顺序。
const envelope = (data, meta = {}) => ({ data, meta: { request_id: 'ai-browser', ...meta } }) // 与真实 JSON 包装保持一致。
const batch = (id) => ({ id, name: `批次${id}`, as_of_date: '2026-11-19', imported_at: '2026-11-20T00:00:00Z', sku_count: 2, record_counts: {}, is_current: id === 1 }) // 给详情提供两个独立批次。
const detail = (batchId, code) => ({ batch_id: batchId, sku_code: code, as_of_date: '2026-11-19', rule_version: '5', style_code: 'ST', style_name: '测试外套', color: '黑', size: 'M', sale_status: 'normal', supplier_code: 'S', supplier_name: '测试供应商', risk: '存在断货风险', inventory_units: 8, coverage_days_display: '约 4 天', coverage_days_raw: '4', sales_start_date: '2026-11-06', sales_end_date: '2026-11-19', recorded_days: 14, missing_days: 0, stockout_days: 0, valid_days: 14, total_sold_units: 28, sales_items: [], average_daily_units_raw: '2', average_daily_units_display: 2, lead_time_days: 6, stock_days: 7, target_days: 13, target_end_date: '2026-12-02', target_units_raw: '26', calculation: 'max(0, ceil(26 - 8))', recommendation_units: 18, warnings: [], latest_review: null, review_history: [] }) // 详情证据由替身直接提供，AI 失败也应可见。
const citation = { document_id: 7, title: '补货规则手册', heading: '供应商计划', position: 3, text_version: 2, index_version: 4, content: '计划下单日按供应商起始日和补货周期推得。' } // 引用内容和版本均模拟真实检索结果。
const saved = (id, batchId, code, question, answer, references, status = 'completed') => ({ id, batch_id: batchId, sku_code: code, request_id: `seed-${id}`, question, answer, references, status, created_at: new Date(Date.UTC(2026, 10, 20, 0, 0, id)).toISOString(), finished_at: new Date(Date.UTC(2026, 10, 20, 0, 1, id)).toISOString(), rule_version: 'v1', index_version: 4, prompt_version: 'v1' }) // 初始历史是真正的服务端响应而非浏览器注入。
async function withApp(run) { // 每种场景用独立后端及浏览器，避免历史和断流状态互相污染。
  const histories = new Map() // 按批次与 SKU 分别保存替身的持久记录。
  const requests = [] // 记录实际发出的分页及 SSE 请求。
  const attempts = new Map() // 失败后的相同问题必须产生新的一次请求。
  const sockets = new Set() // 出错时仍可释放未完成的流连接。
  let nextId = 100 // 新记录 ID 和请求编号在同一测试实例中唯一。
  let failPageTwo = false // 仅供分页错误和重试场景使用。
  const key = (id, code) => `${id}:${code}` // 服务端复合键不依赖当前批次指针。
  const history = (id, code) => { const name = key(id, code); if (!histories.has(name)) histories.set(name, []); return histories.get(name) } // 为每个快照单独建表。
  const backend = createServer(async (request, response) => { // 只实现本用例依赖的公开路由。
    const url = new URL(request.url, 'http://127.0.0.1') // 从实际请求提取 URL 和分页参数。
    const json = (status, value) => { if (!response.destroyed) { response.writeHead(status, { 'Content-Type': 'application/json' }); response.end(JSON.stringify(value)) } } // 统一 JSON 响应。
    if (url.pathname === '/api/auth/me') { json(200, envelope({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf' })); return } // 提供已登录会话和 CSRF。
    if (url.pathname === '/api/import-batches') { json(200, envelope({ items: [batch(1), batch(2)], current_batch_id: 1 }, { page: 1, page_size: 100, total: 2 })); return } // 显式历史批次不改写详情 URL。
    const list = url.pathname.match(/^\/api\/batches\/(\d+)\/skus$/) // 工作台列表支持同一浏览器的真实客户端路由切换。
    if (list && request.method === 'GET') { const id = Number(list[1]); json(200, envelope({ batch_id: id, as_of_date: '2026-11-19', items: [{ sku_code: 'NEW', style_code: 'ST', style_name: '测试外套', color: '黑', size: 'M', supplier_code: 'S', inventory_units: 8, average_daily_units_display: 2, coverage_days_display: '约 4 天', lead_time_days: 6, recommendation_units: 18, risk: '存在断货风险', review_status: '待处理', warnings: [] }] }, { page: 1, page_size: 20, total: 1 })); return } // 仅返回一个可点击的新 SKU 行。
    const match = url.pathname.match(/^\/api\/batches\/(\d+)\/skus\/([^/]+)(?:\/(conversations|chat\/stream))?$/) // 同一复合键的详情、历史和问答。
    if (!match) { json(404, { error: { code: 'NOT_FOUND', message: '接口不存在' } }); return } // 意外接口不可获得伪造数据。
    const id = Number(match[1]); const code = decodeURIComponent(match[2]); const action = match[3] // 保留实际批次和 SKU 身份。
    if (!action && request.method === 'GET') { json(200, envelope(detail(id, code))); return } // 左侧业务证据始终独立于 AI。
    if (action === 'conversations' && request.method === 'GET') { // 提供真实格式的持久历史分页。
      const number = Number(url.searchParams.get('page')); const size = Number(url.searchParams.get('page_size')) // 直接观察 UI 发送的页码。
      requests.push({ type: 'history', id, code, number, size }) // 用请求日志证明分页及上下文归属。
      if (failPageTwo && number === 2) { failPageTwo = false; json(503, { error: { code: 'UNAVAILABLE', message: '历史暂不可用' }, request_id: 'ai-page-error' }); return } // 一次可重试的后端故障。
      const items = history(id, code).slice((number - 1) * size, number * size) // 最新记录优先，服务端而非前端切片。
      json(200, envelope({ batch_id: id, sku_code: code, items }, { page: number, page_size: size, total: history(id, code).length })); return // 只返回同一复合键的记录。
    } // 结束历史路由。
    if (action === 'chat/stream' && request.method === 'POST') { // 严格按真实 POST SSE 契约生成帧。
      let raw = ''; for await (const chunk of request) raw += chunk // 读取页面实际提交的 JSON 问题。
      const question = JSON.parse(raw).question; const count = (attempts.get(question) ?? 0) + 1; attempts.set(question, count) // 同一问题的重试是新一次模型请求。
      requests.push({ type: 'stream', id, code, question, csrf: request.headers['x-csrf-token'], contentType: request.headers['content-type'] }) // 验证页面使用同源 CSRF 和 JSON。
      const recordId = nextId++; const requestId = `ai-run-${recordId}` // HTTP 响应头与所有事件使用相同请求编号。
      const record = { ...saved(recordId, id, code, question, null, [], 'generating'), request_id: requestId, answer: null, references: [], finished_at: null } // 发送前先建立生成中持久记录。
      history(id, code).unshift(record) // 历史 API 能读到正在生成的真实记录。
      response.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8', 'X-Request-ID': requestId, 'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no' }) // 保持 SSE 数据可逐帧读取。
      response.flushHeaders() // 先将响应头送到浏览器，再延迟正文。
      const frame = (type, data = {}) => { if (!response.destroyed && !response.writableEnded) response.write(`event: ${type}\ndata: ${JSON.stringify({ ...data, request_id: requestId })}\n\n`) } // 每帧是标准 event/data 双换行格式。
      const finish = (status, answer = null, references = []) => { record.status = status; record.answer = answer; record.references = references; record.finished_at = new Date().toISOString() } // 对账必须以服务端状态为准。
      frame('stage', { name: 'details' }); await pause(35); frame('stage', { name: 'reviews' }); await pause(35); frame('stage', { name: 'policy' }); await pause(35); frame('stage', { name: 'generate' }) // 故意分块，让用户看到实际执行阶段。
      frame('delta', { text: '临时片段' }); await pause(question === '慢速切换' ? 1100 : 500) // 留出浏览器观察增量预览的时间，不把机器调度抖动误判为功能故障。
      if (question === '模型失败' && count === 1) { finish('failed'); frame('error', { message: '模型暂不可用' }); response.end(); return } // 故障应保留问题以便新请求重试。
      if (question === '连接断开' && count === 1) { finish('interrupted'); response.end(); return } // 无 done 的 HTTP EOF 只能是中断。
      const answer = question === '没有命中' ? '缺少可引用的资料，请人工核对。' : question === '慢速切换' ? '旧批次的迟到回答' : `正式回答：${question}` // 答案由替身服务端决定，不在页面中计算。
      const references = question === '没有命中' ? [] : [citation] // 零命中与命中真实片段分别测试。
      frame('delta', { text: '等待持久对账' }); frame('references', { items: references }); frame('done'); finish('completed', answer, references); response.end() // done 后历史提供不同于预览的规范结果。
      return // SSE 路由不再落入默认 404。
    } // 结束 POST 流路由。
    json(405, { error: { code: 'METHOD_NOT_ALLOWED', message: '方法不允许' } }) // 不接受错误方法。
  }) // 结束受控后端。
  backend.on('connection', (socket) => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)) }) // 记录服务器连接便于清理。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 使用系统分配的端口避免冲突。
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_TEST_PORT: '0', VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}` }, stdio: ['ignore', 'pipe', 'pipe'] }) // 启动完整 Vue 页面。
  let logs = '' // 保留启动失败时可读的输出。
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 捕获随机监听地址。
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 捕获构建及代理异常。
  let browser // finally 中释放浏览器。
  try { // 所有用例共用一致的启动和清理逻辑。
    const started = Date.now() // 限制等待 Vite 的时间。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await pause(50) // 等待真正启动。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 提取浏览器入口。
    assert.ok(address, `Vite 启动失败：${logs}`) // 开发服务器失败不作为测试跳过。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 在真实 Chrome 中验收可见行为。
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } }) // 手机宽度也应可读。
    const open = async (id, code) => { await page.goto(`${address}batches/${id}/skus/${encodeURIComponent(code)}`); await page.getByText(`SKU ${code} ·`).waitFor(); await page.getByRole('textbox', { name: '提问' }).waitFor() } // AI 助手默认展开，直接提供提问入口。
    const ask = async (question) => { await page.getByRole('textbox', { name: '提问' }).fill(question); await page.getByRole('button', { name: '发送问题' }).click() } // 通过用户可见表单发送问题。
    await run({ page, open, ask, requests, history, setFailPageTwo: () => { failPageTwo = true } }) // 场景只能通过界面动作和替身状态驱动。
  } finally { // 断言失败也必须停止浏览器、Vite 与后端。
    await browser?.close() // 先终止正在读取 SSE 的页面。
    vite.kill() // 关闭真实应用服务器。
    for (const socket of sockets) socket.destroy() // 防止长连接让后端关闭挂起。
    await new Promise((resolve) => backend.close(resolve)) // 释放后端随机端口。
  } // 结束资源回收。
} // 结束测试环境。
suite('正常流的阶段、增量、引用和刷新后的服务端历史', async () => { // 验证预览与正式回答严格区分。
  await withApp(async ({ page, open, ask, requests, history }) => { // 使用同一浏览器检查提问与刷新。
    await open(1, 'NORMAL') // 先进入真实 SKU 详情。
    await page.getByText('暂无问答记录。').waitFor() // 空历史不能显示虚构回答。
    await ask('供应商计划依据是什么') // 不同问题通过 POST 传给后端。
    await page.getByText('当前阶段：生成解释').waitFor() // 阶段由 SSE 事件推动。
    await page.getByText('生成中（非正式回答）：临时片段').waitFor() // delta 是临时预览而不是完成建议。
    await page.getByText('正式回答：供应商计划依据是什么').waitFor() // done 后只展示持久历史的正式文本。
    await page.getByText('补货规则手册 · 供应商计划').waitFor() // 命中的引用标题和标题层级可见。
    await page.getByText(citation.content).waitFor() // 服务端片段而非编造的出处可见。
    await page.getByText('文档 #7 · 正文版本 2 · 索引版本 4').waitFor() // 引用保留版本信息。
    assert.equal(await page.getByText('等待持久对账').count(), 0) // 临时片段不进入正式回答。
    assert.deepEqual(requests.find((item) => item.type === 'stream'), { type: 'stream', id: 1, code: 'NORMAL', question: '供应商计划依据是什么', csrf: 'csrf', contentType: 'application/json' }) // 验证 URL、JSON 和 CSRF。
    assert.equal(history(1, 'NORMAL')[0].status, 'completed') // 替身持久记录已提交终态。
    await page.reload(); await page.getByText('SKU NORMAL ·').waitFor() // 默认展开并重新查询后端历史。
    await page.getByText('正式回答：供应商计划依据是什么').waitFor() // 回看并非本地临时缓存。
    await page.getByText(citation.content).waitFor() // 引用也从服务端持久记录恢复。
    assert.ok(requests.filter((item) => item.type === 'history' && item.id === 1 && item.code === 'NORMAL').length >= 2) // 刷新前后分别请求历史。
  }) // 结束正常流场景。
}) // 结束正常流测试。
suite('无命中不造引用，模型失败和断流保留问题可重试', async () => { // 测试三类不同终态。
  await withApp(async ({ page, open, ask, requests }) => { // 同一 SKU 的多次问题应互不覆盖。
    await open(1, 'ERRORS') // 查看独立的业务证据和 AI 历史。
    await ask('没有命中') // 零命中回答不依赖有引用的固定文案。
    await page.getByText('缺少可引用的资料，请人工核对。').waitFor() // 服务端正式回答仍然显示。
    await page.getByText('无充分资料依据。').waitFor() // 空引用必须解释，不伪造政策来源。
    await ask('模型失败'); await page.getByText('本次回答失败，未形成正式建议。').waitFor() // error 事件经对账后必须保留失败状态。
    await page.getByText('本次回答失败，未形成正式建议。').waitFor() // 半段 delta 不得标为完成。
    assert.equal(await page.locator('.ai-messages').getByText('临时片段').count(), 0) // 失败历史不包含预览。
    assert.equal(await page.getByRole('textbox', { name: '提问' }).inputValue(), '模型失败') // 输入保留可重试的问题。
    await page.getByRole('button', { name: '重试此问题' }).click(); await page.getByRole('button', { name: '发送问题' }).click() // 重试提交同一问题产生新记录。
    await page.getByText('正式回答：模型失败').waitFor() // 新请求完成后展示其持久回答。
    assert.equal(requests.filter((item) => item.type === 'stream' && item.question === '模型失败').length, 2) // 不能复用旧请求编号或旧答案。
    await ask('连接断开'); await page.getByText('本次回答已中断，未形成正式建议。').waitFor() // 无 done 的 EOF 经服务端对账只能是中断。
    await page.getByText('本次回答已中断，未形成正式建议。').waitFor() // 对账显示服务端中断终态。
    assert.equal(await page.locator('.ai-messages').getByText('临时片段').count(), 0) // 中断历史不含半段正式回答。
    assert.equal(await page.getByRole('textbox', { name: '提问' }).inputValue(), '连接断开') // 断流同样保留原问题。
    await page.getByRole('button', { name: '重试此问题' }).first().click(); await page.getByRole('button', { name: '发送问题' }).click() // 用户仍可触发新的模型调用。
    await page.getByText('正式回答：连接断开').waitFor() // 成功重试成为独立完成记录。
    await page.getByText('当前可售库存', { exact: false }).first().waitFor() // AI 故障不能阻断左侧证据。
    await page.getByRole('heading', { name: '决策建议 · 人工复核' }).waitFor() // 人工复核仍可使用。
  }) // 结束错误与断流场景。
}) // 结束错误处理测试。
suite('切换 SKU 和批次后隔离迟到流及历史', async () => { // 检验跨上下文串话风险。
  await withApp(async ({ page, open, ask, requests, history }) => { // 在同一浏览器中导航到不同复合键。
    await open(1, 'OLD'); await ask('慢速切换') // 在旧页面启动迟到回答。
    await page.getByText('生成中（非正式回答）：临时片段').waitFor() // 确认旧流确实已经开始。
    await page.getByRole('link', { name: '返回风险列表' }).click(); await page.getByRole('heading', { name: '补货工作台' }).waitFor() // 通过 Vue Router 离开旧详情以真正触发组件卸载。
    await page.getByRole('row', { name: /NEW/ }).getByRole('link', { name: '查看详情' }).click(); await page.getByText('SKU NEW ·').waitFor() // 通过工作台链接进入另一 SKU，不以整页刷新掩盖竞态。
    await page.getByRole('textbox', { name: '提问' }).waitFor() // 新组件默认展开并读取历史。
    await page.getByText('暂无问答记录。').waitFor() // 新 SKU 不继承旧会话。
    await ask('新 SKU 的问题'); await page.getByText('正式回答：新 SKU 的问题').waitFor() // 新上下文仍能正常提问。
    await pause(1250) // 等旧服务端超过延迟点后再核查页面。
    assert.equal(await page.getByText('旧批次的迟到回答').count(), 0) // 旧流不得覆盖新页面。
    assert.equal(await page.getByText('慢速切换').count(), 0) // 旧问题也不得泄露到新 SKU。
    await open(2, 'NEW') // 同名 SKU 在另一个批次必须独立。
    await page.getByText('暂无问答记录。').waitFor() // 批次变化同样不继承历史。
    assert.equal(await page.getByText('正式回答：新 SKU 的问题').count(), 0) // 旧批次正式回答不得串入。
    assert.ok(requests.some((item) => item.type === 'history' && item.id === 2 && item.code === 'NEW')) // 历史 GET 使用新批次和 SKU。
    assert.equal(history(2, 'NEW').length, 0) // 后端新复合键也确实无记录。
  }) // 结束路由竞态场景。
}) // 结束上下文隔离测试。
suite('分页读取服务端历史，故障后可刷新重试', async () => { // 以真实二十一条记录触发第二页。
  await withApp(async ({ page, open, requests, history, setFailPageTwo }) => { // 后端替身控制历史总量及一次故障。
    for (let id = 1; id <= 21; id += 1) history(1, 'PAGED').unshift(saved(id, 1, 'PAGED', `历史问题 ${id}`, `历史回答 ${id}`, [])) // 服务端排序为最新在前。
    await open(1, 'PAGED') // 页面首次读取默认第一页。
    await page.getByText('历史问题 21').waitFor() // 第一页可读到最新记录。
    assert.equal(await page.locator('.ai-messages').getByText('历史问题 1', { exact: true }).count(), 0) // 第一页不能自行显示超出二十条的记录。
    const pagination = page.getByRole('navigation', { name: '对话分页' }) // 操作专属对话分页而非 SKU 列表分页。
    await pagination.getByText('第 1 / 2 页').waitFor() // 页数取服务端 total。
    setFailPageTwo(); await pagination.getByRole('button', { name: '下一页' }).click() // 第二页第一次模拟 HTTP 503。
    await page.getByText('历史暂不可用').waitFor() // 错误反馈不阻断详情。
    await page.getByRole('button', { name: '刷新历史' }).click() // 故障后可重新读取历史。
    await page.getByText('历史问题 21').waitFor() // 刷新恢复服务端首页。
    await pagination.getByRole('button', { name: '下一页' }).click(); await page.locator('.ai-messages').getByText('历史问题 1', { exact: true }).waitFor() // 正常翻页得到最旧的一条。
    await pagination.getByText('第 2 / 2 页').waitFor() // 当前页反映后端分页结果。
    assert.equal(await page.getByText('历史问题 21').count(), 0) // 翻页替换而非拼接上一页。
    assert.ok(requests.some((item) => item.type === 'history' && item.id === 1 && item.code === 'PAGED' && item.number === 2 && item.size === 20)) // 真正向后端请求第二页。
  }) // 结束分页场景。
}) // 结束历史分页测试。
