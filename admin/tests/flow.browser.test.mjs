// 第一步：用真实浏览器串联所有运营页面，受控接口只提供可检查的服务端契约。
import assert from 'node:assert/strict' // 用外部可见结果与实际请求验证页面行为。
import { spawn } from 'node:child_process' // 启动完整 Vite 应用。
import { existsSync } from 'node:fs' // Chrome 缺席时明确标记跳过。
import { readFile } from 'node:fs/promises' // 读取浏览器下载的真实字节。
import { createServer } from 'node:http' // 用独立 HTTP 服务保存测试状态。
import test from 'node:test' // 复用现有 Node 测试入口。
import { chromium } from 'playwright-core' // 页面交互由真实 Chrome 完成。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 与项目其他浏览器用例一致。
const suite = existsSync(chrome) ? test : test.skip // 不把没有运行的浏览器场景记为通过。
const names = ['skus.csv', 'daily_sales.csv', 'inventory.csv', 'suppliers.csv'] // 四文件缺一不可。
const files = (inventory = 8, invalid = false) => ({ // 构造不同快照以及一份真正含负库存的阻断输入。
  'skus.csv': 'sku_code,style_code,style_name,color,size,supplier_code,sale_status,start_sale_date\nFLOW-HIGH,FLOW,测试外套,黑,M,S,normal,2026-11-06\nFLOW-NULL,FLOW,测试外套,黑,L,S,normal,2026-11-06\nFLOW-ZERO,FLOW,测试外套,黑,S,S,normal,2026-11-06\n', // 三个 SKU 分别覆盖有建议、缺数据及确定零。
  'daily_sales.csv': 'sku_code,sale_date,sold_units,stockout\n' + Array.from({ length: 14 }, (_, day) => ['FLOW-HIGH', 'FLOW-ZERO', ...(day < 6 ? ['FLOW-NULL'] : [])].map((code) => `${code},2026-11-${String(day + 6).padStart(2, '0')},2,false\n`).join('')).join(''), // 第三个 SKU 只有六个记录日，其余八个已在售日按零销量计入有效日。
  'inventory.csv': `sku_code,available_units\nFLOW-HIGH,${invalid ? -1 : inventory}\nFLOW-ZERO,26\n`, // v5 交期六天加默认备货七天，日均两件目标二十六件；二十六件对应零参考量。
  'suppliers.csv': 'supplier_code,supplier_name,lead_time_days\nS,测试供应商,6\n', // v4 供应商仅交期三列。
}) // 结束可编辑测试输入。
const ok = (data, meta = {}) => ({ data, meta: { request_id: 'flow-browser', ...meta } }) // 对齐后端 JSON 封装。
const row = (id, code, inventory, reviews, stockDays = 7) => { // 返回值只根据服务端保存的批次与 SKU 构造。
  const missing = code === 'FLOW-NULL' // 缺库存阻断自动建议；缺销售行在已知在售窗口内计为零销量。
  const stock = missing ? null : code === 'FLOW-ZERO' ? 26 : inventory // 库存事实来自批次快照。
  const zero = !missing && stock >= 2 * (6 + stockDays) // Q=max(0,ceil(2×(6+备货天数)−I))。
  const coverage = missing ? null : Math.floor(stock / 2) // 日均两件时覆盖天数向下取整。
  return { batch_id: id, sku_code: code, style_code: 'FLOW', style_name: '测试外套', color: '黑', size: code === 'FLOW-HIGH' ? 'M' : code === 'FLOW-ZERO' ? 'S' : 'L', supplier_code: 'S', supplier_name: '测试供应商', sale_status: 'normal', start_sale_date: '2026-11-06', as_of_date: '2026-11-19', rule_version: '5', inventory_units: stock, average_daily_units_raw: missing ? '6/7' : '2', average_daily_units_display: missing ? 1 : 2, average_daily_units_display_2dp: missing ? '0.86' : '2.00', coverage_days_raw: missing ? null : String(coverage), coverage_days_display: missing ? null : `约 ${coverage} 天`, lead_time_days: 6, stock_days: stockDays, safety_days: null, target_days: 6 + stockDays, target_end_date: '2026-12-02', target_units_raw: missing ? null : String(2 * (6 + stockDays)), calculation: missing ? null : `max(0, ceil(${2 * (6 + stockDays)} - ${stock}))`, recommendation_units: missing ? null : zero ? 0 : 2 * (6 + stockDays) - stock, risk: missing ? '需人工核查' : zero ? '库存充足' : '存在断货风险', review_status: reviews.at(-1)?.action === 'adjust' ? '已调整' : reviews.at(-1)?.action === 'confirm' ? '已确认' : reviews.length ? '待补数据' : '待处理', warnings: missing ? [{ code: 'MISSING_INVENTORY', message: '缺少库存记录' }] : [], sales_start_date: '2026-11-06', sales_end_date: '2026-11-19', recorded_days: missing ? 6 : 14, missing_days: missing ? 8 : 0, stockout_days: 0, valid_days: 14, total_sold_units: missing ? 12 : 28, sales_items: missing ? Array.from({ length: 14 }, (_, day) => ({ sale_date: `2026-11-${String(day + 6).padStart(2, '0')}`, sold_units: day < 6 ? 2 : 0, stockout: false, included: true, inferred_zero: day >= 6 })) : [], latest_review: reviews.at(-1) ?? null, review_history: reviews.toReversed() } // 替身返回 v4 交期快照事实，页面不得重算。
} // 结束响应样本生成。
async function upload(page, content) { // 同一工作簿的模拟字节包含本次库存值。
  await page.getByLabel('选择 Excel 工作簿').setInputFiles({ name: 'import.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from(JSON.stringify(content)) })
} // 结束上传辅助步骤。
suite('空浏览器登录至导出、跨批次与资料重建的完整流程', { timeout: 120000 }, async () => { // 第二步：同一会话连续走完闭环。
  const batches = [] // 仅成功导入才追加服务端快照。
  const reviews = new Map() // 复核以批次和 SKU 为复合键持久保存。
  const conversations = new Map() // 问答也按复合键保存，不能跨批次复用。
  const requests = [] // 观察无请求按钮及受保护写操作。
  let currentId = null // 空浏览器及空数据库起步。
  let authorized = false // 服务端 cookie 是唯一认证依据。
  let document = { id: 7, category: 'replenishment_policy', title: '补货政策', content: '# 旧政策\n旧版引用片段', text_version: 1, active_index_version: 1, index_status: 'updated', index_error: null, updated_at: '2026-11-19T10:00:00Z', created_at: '2026-11-19T10:00:00Z' } // 资料修改前旧引用真实存在于替身状态。
  let activeContent = document.content // 编辑正文时仍检索已激活旧版。
  let build = null // 索引任务与正文版本分开。
  let failModel = false // 故障只影响下一轮 AI，不影响复核与导出。
  let sequence = 1 // 服务端分配复核及对话编号。
  const key = (id, code) => `${id}:${code}` // 复合键与当前指针解耦。
  const savedReviews = (id, code) => reviews.get(key(id, code)) ?? [] // 返回该快照实际保存的记录。
  const savedChat = (id, code) => conversations.get(key(id, code)) ?? [] // 返回该快照实际保存的会话。
  const backend = createServer(async (request, response) => { // 所有数据都从浏览器的 HTTP 请求进入服务端替身。
    const url = new URL(request.url, 'http://127.0.0.1') // 分离 URL 路径和筛选参数。
    const send = (status, payload, headers = {}) => { response.writeHead(status, { 'Content-Type': 'application/json', ...headers }); response.end(JSON.stringify(payload)) } // 成功与错误使用相同发送入口。
    const fail = (status, code, message, details) => send(status, { error: { code, message, ...(details ? { details } : {}) }, request_id: 'flow-browser' }) // 错误行保留服务端定位。
    const session = authorized && (request.headers.cookie ?? '').includes('session=flow-test') // 不接受页面自行宣称的身份。
    if (url.pathname === '/api/auth/me') { session ? send(200, ok({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf-flow' })) : fail(401, 'UNAUTHORIZED', '请先登录'); return } // 刷新时由 cookie 恢复身份。
    if (url.pathname === '/api/auth/login' && request.method === 'POST') { let input = ''; for await (const chunk of request) input += chunk; if (JSON.parse(input).password !== 'valid-pass') { fail(401, 'UNAUTHORIZED', '账号或密码错误'); return } authorized = true; send(200, ok({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf-flow' }), { 'Set-Cookie': 'session=flow-test; HttpOnly; SameSite=Lax; Path=/' }); return } // 登录签发真实浏览器 cookie。
    if (!session) { fail(401, 'UNAUTHORIZED', '请先登录'); return } // 其他端点均受登录保护。
    requests.push(`${request.method} ${url.pathname}`) // 记录实际网络行为以验证空按钮。
    if (request.method !== 'GET' && request.headers['x-csrf-token'] !== 'csrf-flow') { fail(403, 'CSRF_INVALID', '防伪令牌无效'); return } // 每次写入必须带内存 CSRF。
    if (url.pathname === '/api/import-batches' && request.method === 'GET') { send(200, ok({ items: batches.toReversed().map((item) => ({ ...item, is_current: item.id === currentId })), current_batch_id: currentId }, { page: 1, page_size: 100, total: batches.length })); return } // 批次历史由服务端指针决定。
    if (url.pathname === '/api/import-batches/workbook/inspect' && request.method === 'POST') { send(200, ok({ as_of_date: '2026-11-19', issues: [] })); return }
    if (url.pathname === '/api/import-batches/workbook/validate' || url.pathname === '/api/import-batches/workbook' && request.method === 'POST') { // 两阶段都读取本次提交的四表工作簿。
      let multipart = ''; for await (const chunk of request) multipart += chunk.toString() // 消耗真正的 multipart 字节。
      assert.ok(multipart.includes('name="workbook"; filename="import.xlsx"')) // 缺文件不可能通过服务端。
      const invalid = multipart.includes('FLOW-HIGH,-1') // 只根据上传内容决定阻断结果。
      const issue = { file: '当前库存', row: 2, field: 'available_units', code: 'INVALID_INTEGER', message: '库存件数必须为非负整数' } // 定位到实际构造的负库存行。
      const summary = Object.fromEntries(names.map((name) => [name, { file: name, total_rows: 1, valid_rows: invalid && name === 'inventory.csv' ? 0 : 1, error_rows: invalid && name === 'inventory.csv' ? 1 : 0 }])) // 文件统计由本次检查给出。
      if (url.pathname.endsWith('/validate')) { send(200, ok({ valid: !invalid, files: summary, issues: invalid ? [issue] : [] })); return } // 预检永不写批次。
      if (invalid) { fail(422, 'IMPORT_INVALID', '工作簿校验失败，未导入批次', [issue]); return } // 正式导入复检阻断且不移动指针。
      const id = batches.length + 1 // 成功才分配新编号。
      const inventory = Number(JSON.parse(multipart.match(/name="workbook"; filename="import.xlsx"[\s\S]*?\r\n\r\n([^\r]*)/)?.[1] ?? '{}')['inventory.csv']?.match(/FLOW-HIGH,(\d+)/)?.[1]) // 限定在库存文件部分读取值，避免把销量日期误当库存。
      const name = multipart.includes('新版批次') ? '新版批次' : '旧版批次' // 批次名称随用户表单输入而变化。
      batches.push({ id, name, inventory, as_of_date: '2026-11-19', rule_version: '5', safety_days: null, imported_at: '2026-11-20T10:00:00Z', sku_count: 3, record_counts: Object.fromEntries(names.map((entry) => [entry, summary[entry].total_rows])) }) // v4 历史快照不保存安全天数。
      currentId = id // 仅在提交成功时更换当前批次。
      send(200, ok({ batch_id: id, current_batch_id: id, files: summary })); return // 返回客户端预期的正式导入响应。
    } // 结束两阶段导入。
    if (url.pathname === '/api/import-batches/current' && request.method === 'PUT') { let input = ''; for await (const chunk of request) input += chunk; currentId = JSON.parse(input).batch_id; send(200, ok({ current_batch_id: currentId })); return } // 历史批次通过真实写接口切换。
    const sku = url.pathname.match(/^\/api\/batches\/(\d+)\/skus(?:\/([^/]+))?(?:\/(reviews|conversations|chat\/stream))?$/) // 详情、会话与复核共享复合键。
    if (sku) { // 批次 ID 和 SKU 编号均从请求 URL 读取。
      const id = Number(sku[1]); const code = decodeURIComponent(sku[2] ?? ''); const action = sku[3]; const snapshot = batches.find((item) => item.id === id) // 任何历史查询都必须定位原始批次。
      if (!snapshot) { fail(404, 'BATCH_NOT_FOUND', '批次不存在'); return } // 不伪造不存在的快照。
      if (!code && request.method === 'GET') { const sort = url.searchParams.get('sort') ?? 'risk'; const entries = ['FLOW-NULL', 'FLOW-HIGH', 'FLOW-ZERO'].map((value) => row(id, value, snapshot.inventory, savedReviews(id, value))); const items = sort === 'sku_code' ? entries.toSorted((a, b) => a.sku_code.localeCompare(b.sku_code)) : entries; send(200, ok({ batch_id: id, as_of_date: snapshot.as_of_date, items }, { page: 1, page_size: 20, total: items.length })); return } // 由服务端执行用户选择的排序。
      if (!['FLOW-HIGH', 'FLOW-NULL', 'FLOW-ZERO'].includes(code)) { fail(404, 'SKU_NOT_FOUND', 'SKU 不存在'); return } // 无固定生产页面数据。
      if (!action && request.method === 'GET') { send(200, ok(row(id, code, snapshot.inventory, savedReviews(id, code), Number(url.searchParams.get('stock_days') ?? 7)))); return } // 详情与列表消费同一快照。
      if (action === 'reviews' && request.method === 'POST') { // 复核仅追加记录，不写库存。
        assert.ok(request.headers['idempotency-key']) // 双击与重试必须有幂等键。
        let raw = ''; for await (const chunk of request) raw += chunk // 读取用户操作而非前端建议计算。
        const input = JSON.parse(raw); assert.ok(Number.isInteger(input.stock_days) && input.stock_days >= 1 && input.stock_days <= 365); const decision = row(id, code, snapshot.inventory, savedReviews(id, code), input.stock_days) // 服务端自己确定原建议。
        const record = { id: sequence++, batch_id: id, sku_code: code, action: input.action, stock_days: input.stock_days, rule_version: '5', original_units: decision.recommendation_units, final_units: input.action === 'needs_data' ? null : input.final_units, reason: input.reason ?? null, operator_id: 1, created_at: '2026-11-20T10:30:00Z' } // v4 后端保留原始参考量，最终量来自提交，状态须核对原参考量。
        reviews.set(key(id, code), [...savedReviews(id, code), record]) // 每次主动复核增加一条历史。
        send(200, ok(record)); return // 返回持久记录而非临时前端状态。
      } // 结束复核写入。
      if (action === 'conversations' && request.method === 'GET') { const items = savedChat(id, code).toReversed(); send(200, ok({ batch_id: id, sku_code: code, items }, { page: 1, page_size: 20, total: items.length })); return } // 旧问答引用保留历史版本。
      if (action === 'chat/stream' && request.method === 'POST') { // 事件实际从后端按阶段写入流。
        let raw = ''; for await (const chunk of request) raw += chunk // 保留用户输入的不同问题。
        const question = JSON.parse(raw).question; const requestId = `flow-chat-${sequence}` // 每轮服务端请求标识独立。
        const citation = { document_id: document.id, title: document.title, heading: '补货政策', position: 0, content: activeContent, text_version: document.active_index_version, index_version: document.active_index_version } // 只能引用当前已激活的文档版本。
        const status = failModel ? 'failed' : 'completed' // 模型不可用仅让本轮失败。
        const record = { id: sequence++, batch_id: id, sku_code: code, request_id: requestId, question, answer: status === 'completed' ? `解释：${question}` : null, references: status === 'completed' ? [citation] : [], status, created_at: '2026-11-20T10:40:00Z', finished_at: '2026-11-20T10:41:00Z', rule_version: '5', prompt_version: 'v1', index_version: document.active_index_version } // 保存当时引用和完整性状态。
        conversations.set(key(id, code), [...savedChat(id, code), record]) // 新版本不改写旧答案。
        response.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8', 'X-Request-ID': requestId }) // POST SSE 使用响应头传递请求 ID。
        const frame = (type, data = {}) => response.write(`event: ${type}\ndata: ${JSON.stringify({ ...data, request_id: requestId })}\n\n`) // 标准 SSE 帧可被浏览器分块解析。
        frame('stage', { name: 'details' }); frame('stage', { name: 'reviews' }); frame('stage', { name: 'policy' }); frame('stage', { name: 'generate' }) // 阶段来自已执行工具顺序。
        if (failModel) { frame('error', { message: '模型暂不可用' }); failModel = false } else { frame('delta', { text: record.answer }); frame('references', { items: [citation] }); frame('done') } // 故障绝不发送完成帧。
        response.end(); return // 结束本轮流。
      } // 结束 AI 路由。
    } // 结束 SKU 接口。
    if (url.pathname === '/api/reviews' && request.method === 'GET' || url.pathname === '/api/reviews/export' && request.method === 'GET') { // 同一筛选条件用于浏览和下载。
      const batchId = Number(url.searchParams.get('batch_id')); const entries = [...reviews.values()].flat().filter((entry) => !batchId || entry.batch_id === batchId) // 由服务端执行历史批次筛选。
      if (url.pathname.endsWith('/export')) { const csv = '﻿批次ID,SKU,动作,原建议量,最终量,原因/备注,操作者ID,复核时间\r\n' + entries.map((entry) => `${entry.batch_id},${entry.sku_code},${entry.action},${entry.original_units ?? ''},${entry.final_units ?? ''},${entry.reason ?? ''},${entry.operator_id},${entry.created_at}\r\n`).join(''); response.writeHead(200, { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="review-results.csv"' }); response.end(csv); return } // 文件内容来自服务端记录。
      send(200, ok({ items: entries.toReversed() }, { page: 1, page_size: 20, total: entries.length })); return // 历史查询默认最新优先。
    } // 结束复核查询。
    if (url.pathname === '/api/documents' && request.method === 'GET') { const { content, ...metadata } = document; send(200, ok({ items: [metadata] }, { page: 1, page_size: 20, total: 1 })); return } // 列表不返回正文。
    if (url.pathname === '/api/documents/7' && request.method === 'GET') { send(200, ok(document)); return } // 编辑页读取真实保存的正文。
    if (url.pathname === '/api/documents/7' && request.method === 'PUT') { let raw = ''; for await (const chunk of request) raw += chunk; document = { ...document, content: JSON.parse(raw).content, text_version: 2, index_status: 'queued' }; build = { id: 1, status: 'queued', error: null, document_count: 1, completed_count: 0 }; send(200, ok({ ...document, index_build_id: build.id })); return } // 正文保存自动将新版本排队。
    if (url.pathname === '/api/documents/reindex/current' && request.method === 'GET') { if (build?.status === 'queued') { build.status = 'building'; document.index_status = 'building' } else if (build?.status === 'building') { build = { ...build, status: 'updated', completed_count: 1 }; document.index_status = 'updated'; document.active_index_version = document.text_version; activeContent = document.content } send(200, ok(build)); return } // 轮询后台状态才激活新片段。
    fail(404, 'NOT_FOUND', '接口不存在') // 未定义页面请求直接失败，避免虚假的成功。
  }) // 结束隔离后端替身。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 让系统选择独立本地端口。
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}`, VITE_TEST_PORT: '0' }, stdio: ['ignore', 'pipe', 'pipe'] }) // 真实页面仅把 API 代理给受控服务。
  let logs = '' // 启动输出仅用于读取浏览器地址。
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 捕获监听端口。
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 出错时给出可诊断日志。
  let browser // finally 保证资源释放。
  try { // 第三步：只通过用户可见的表单和导航驱动业务行为。
    const started = Date.now() // Vite 等待有上限。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50)) // 真正启动后才打开页面。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 取得当前隔离页面 URL。
    assert.ok(address, `Vite 启动失败：${logs}`) // 启动失败不算验收通过。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 真实 Chrome 含空会话与下载支持。
    const page = await browser.newPage({ acceptDownloads: true, viewport: { width: 390, height: 844 } }) // 手机宽度验收且允许保存文件。
    await page.goto(`${address}workspace`) // 从空会话直达受保护工作台。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 先执行真实路由守卫。
    await page.getByRole('textbox', { name: '账号' }).fill('operator') // 手工输入本地测试账号。
    await page.locator('input[name="password"]').fill('valid-pass') // 密码不存入浏览器缓存。
    await page.getByRole('button', { name: '登录' }).click() // 浏览器取得 HttpOnly cookie 与 CSRF。
    await page.getByRole('heading', { name: '还没有可查看的补货批次' }).waitFor() // 无批次时呈现居中空状态，而非裸露提示文字。
    assert.equal(await page.locator('.workspace-empty-card.workspace-card').count(), 1) // 卡片复用工作台统一样式。
    await page.locator('.workspace-empty-card').getByRole('link', { name: '前往导入' }).click() // 空状态按钮直接进入导入。
    await page.getByLabel('批次名称').fill('旧版批次') // 指定第一批名称。
    await page.getByLabel('数据基准日').fill('2026-11-19') // 使用样本快照基准日。
    await upload(page, files(8, true)) // 首次库存文件真的包含负数。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 服务端应逐行返回阻断错误。
    await page.getByRole('row', { name: /当前库存 2 可售库存 库存件数必须为非负整数/ }).waitFor() // 用户可定位工作表、行及中文列标题。
    assert.equal(currentId, null) // 失败不创建或切换批次。
    await upload(page, files(8)) // 运营人员替换错误文件后重新预检。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 新文件必须重新校验。
    await page.getByText('检查通过', { exact: false }).first().waitFor() // 未入库阶段与正式成功不同。
    await page.getByRole('button', { name: '确认导入' }).click() // 再次提交完整四表工作簿。
    await page.getByRole('status').filter({ hasText: '已经成功导入' }).first().waitFor() // 成功来自正式响应。
    assert.equal(currentId, 1) // 后端才分配第一批编号。
    await page.getByRole('link', { name: '补货工作台', exact: true }).click() // 进入当前批次风险列表。
    await page.getByRole('row', { name: /FLOW-HIGH/ }).waitFor() // 风险行来自批次一。
    const batchFacts = page.locator('.batch-card .batch-hero-facts')
    assert.doesNotMatch(await batchFacts.innerText(), /UTC[+-]\d+|规则版本/) // 顶部批次卡不显示时区和规则版本。
    assert.match(await batchFacts.locator('div').nth(1).locator('small').innerText(), /^(刚刚|约 \d+ (分钟|小时|天)前)$/) // 保留相对导入时间。
    assert.match(await batchFacts.locator('div').nth(2).locator('small').innerText(), /新品从开始在售日期起算 · \d+ 个 SKU/) // 保留统计说明和 SKU 数。
    assert.match(await page.getByRole('row', { name: /FLOW-HIGH/ }).innerText(), /约 2.00 件\/天[\s\S]*约 4 天/) // 销量改为双行展示后仍核对日均与覆盖天数。
    assert.ok(await page.getByRole('row', { name: /FLOW-NULL/ }).getByText('—', { exact: true }).count()) // null 不伪装成零。
    assert.ok(await page.getByRole('row', { name: /FLOW-ZERO/ }).getByText('0', { exact: true }).count()) // 确定的零参考量不等于无建议。
    await page.getByRole('row', { name: /FLOW-HIGH/ }).getByText('6', { exact: true }).waitFor() // 交期独立列展示。
    await page.getByLabel('排序').selectOption('sku_code') // 使用排序控件触发服务器请求。
    await page.waitForURL(/sort=sku_code/) // 地址保存覆盖后的排序。
    assert.ok(requests.includes('GET /api/batches/1/skus')) // 服务端承担排序而非页面本地改动。
    await page.getByRole('row', { name: /FLOW-HIGH/ }).getByRole('link', { name: '查看详情' }).click() // 打开风险 SKU 证据。
    await page.getByText('SKU FLOW-HIGH ·').waitFor() // 详情与第一批 ID 绑定。
    assert.equal(await page.getByLabel('最终补货量（件）').inputValue(), '18') // v4 系统将服务端参考量预填为唯一可编辑最终量。
    assert.equal(await page.getByRole('radio').count(), 0) // v4 不再要求运营切换确认/调整模式。
    await page.getByRole('textbox', { name: '提问' }).fill('旧政策如何补货') // AI 默认展开，问题由用户输入。
    await page.getByRole('button', { name: '发送问题' }).click() // 实际 POST SSE 问答。
    await page.getByText('解释：旧政策如何补货').waitFor() // 正式回答由持久历史回读。
    await page.getByText('旧版引用片段', { exact: false }).first().waitFor() // 引用来自当时已激活文档。
    await page.getByRole('button', { name: '确认参考量并保存' }).click() // 有建议量即可提交已预填的最终量，AI 不代替人工确认。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 复核由服务端保存后提示。
    const beforeNotice = requests.length // 采购通知尚未接入，不显示可操作入口。
    const notice = page.locator('.review-procure') // 保留名称的采购占位按钮不能触发请求。
    await notice.getByText('通知采购系统').waitFor() // 占位入口仍可辨认。
    assert.equal(await notice.count(), 1) // 页面只提供一个不执行采购动作的入口。
    await notice.click() // 点击空处理器也不能调用采购接口。
    assert.equal(requests.length, beforeNotice) // 不产生后台请求。
    assert.equal(await page.getByText('已通知', { exact: false }).count(), 0) // 页面不捏造已通知状态。
    await page.getByRole('link', { name: '业务资料' }).click() // 在完整流程中修改政策依据。
    await page.getByRole('link', { name: '补货政策' }).click() // 进入真实文档详情。
    await page.getByRole('textbox', { name: 'Markdown 正文', exact: true }).fill('# 新政策\n新版引用片段') // 新正文尚未检索生效。
    await page.getByRole('button', { name: '保存正文' }).click() // 仅更新文本版本。
    await page.getByText('索引已自动建立并激活', { exact: false }).waitFor({ timeout: 15000 }) // 轮询报告成功才激活。
    assert.equal(document.active_index_version, 2) // 替身服务端版本随任务推进。
    await page.goto(`${address}batches/1/skus/FLOW-HIGH`) // 重新打开旧批次同一 SKU。
    await page.getByText('SKU FLOW-HIGH ·').waitFor() // 业务证据不依赖模型或资料检索。
    await page.getByText('旧版引用片段', { exact: false }).first().waitFor() // 默认展开的历史引用没有被重建改写。
    await page.getByRole('textbox', { name: '提问' }).fill('新政策如何补货') // 同一 SKU 继续追问新版资料。
    await page.getByRole('button', { name: '发送问题' }).click() // 新请求只能引用当前已激活版本。
    await page.getByText('新版引用片段', { exact: false }).first().waitFor() // 新旧引用同时可回看。
    assert.equal(savedChat(1, 'FLOW-HIGH')[0].references[0].index_version, 1) // 旧消息仍指向旧索引。
    assert.equal(savedChat(1, 'FLOW-HIGH')[1].references[0].index_version, 2) // 新消息使用重建后的索引。
    failModel = true // 下一轮让模型返回错误事件。
    await page.getByRole('textbox', { name: '提问' }).fill('模型暂不可用时怎么办') // 问题仍为真实输入。
    await page.getByRole('button', { name: '发送问题' }).click() // 只让助手失败。
    await page.getByText('本次回答失败，未形成正式建议。').first().waitFor() // 错误流不能冒充完成回答。
    await page.getByLabel('最终补货量（件）').fill('0') // 模型故障不妨碍人工将最终量调成零。
    await page.getByRole('button', { name: '保存调整' }).click() // 新版调整无需填写备注，仍保存到后端。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 同一 SKU 追加第二次复核。
    await page.getByRole('link', { name: '复核记录' }).click() // 查询第一批当前快照的持久历史。
    await page.getByRole('row', { name: /FLOW-HIGH.*已调整.*18.*0/ }).waitFor() // 最新无备注调整仍展示原参考量与最终零件。
    await page.getByRole('row', { name: /FLOW-HIGH.*已确认.*18/ }).waitFor() // 先前的确认记录没有被调整覆盖。
    const downloading = page.waitForEvent('download') // 由 Chrome 接收后端真实附件。
    await page.getByRole('button', { name: '导出复核结果' }).click() // 用户主动导出复核记录。
    const download = await downloading // 等浏览器实际写入文件。
    const csv = await readFile(await download.path(), 'utf8') // 检查 UTF-8 BOM 及服务端字节。
    assert.ok(csv.startsWith('﻿批次ID,SKU,动作')) // 不是前端伪造空文件。
    assert.match(csv, /1,FLOW-HIGH,adjust,18,0,/) // v4 无备注调整仍导出真实最终量及状态。
    await page.getByRole('link', { name: '数据导入' }).click() // 新快照由同一浏览器继续上传。
    await page.getByLabel('批次名称').fill('新版批次') // 第二批名称不同。
    await page.getByLabel('数据基准日').fill('2026-11-19') // 相同日期但独立库存。
    await upload(page, files(20)) // 同一 SKU 新库存改为二十。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 上传内容必须重走预检。
    await page.getByText('检查通过', { exact: false }).first().waitFor() // 第二批服务端确认有效。
    await page.getByRole('button', { name: '确认导入' }).click() // 独立导入后切换到新指针。
    await page.getByRole('status').filter({ hasText: '已经成功导入' }).first().waitFor() // 以接口响应判断新批成功。
    assert.equal(currentId, 2) // 新批次成为当前。
    await page.getByRole('link', { name: '补货工作台', exact: true }).click() // 列表重载新批次。
    await page.getByRole('row', { name: /FLOW-HIGH/ }).waitFor() // 同 SKU 但建议已变为零。
    assert.match(await page.getByRole('row', { name: /FLOW-HIGH/ }).innerText(), /约 2.00 件\/天[\s\S]*约 10 天/) // 新覆盖显示整数且来自第二批响应。
    await page.getByRole('row', { name: /FLOW-HIGH/ }).getByRole('link', { name: '查看详情' }).click() // 进入新批同 SKU。
    await page.getByText('SKU FLOW-HIGH ·').waitFor() // URL 的批次是二。
    await page.getByText('暂无问答记录。').waitFor() // 默认展开的新会话上下文独立。
    await page.getByRole('link', { name: '数据导入' }).click() // 从详情切换历史批次。
    await page.getByRole('row', { name: /旧版批次/ }).getByRole('button', { name: '切换' }).click() // 明确请求历史指针。
    await page.getByRole('heading', { name: '补货工作台' }).waitFor() // 切批后退出详情。
    assert.equal(currentId, 1) // 旧批次快照仍可选。
    await page.getByRole('row', { name: /FLOW-HIGH/ }).waitFor() // 恢复旧批次风险。
    assert.match(await page.getByRole('row', { name: /FLOW-HIGH/ }).innerText(), /约 4 天/) // 旧库存未被第二批覆盖。
    assert.equal(await page.getByRole('link', { name: /工程评测|诊断|AI 调用日志/ }).count(), 0) // 运营导航不含工程页。
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) // 手机宽度不整体横向溢出。
  } finally { // 第四步：失败也关闭本次创建的所有资源。
    await browser?.close() // 先关闭下载和 SSE 连接。
    if (vite.exitCode === null && vite.signalCode === null) { const closed = new Promise((resolve) => vite.once('close', resolve)); vite.kill(); await closed } // 等待独立 Vite 退出。
    await new Promise((resolve) => backend.close(resolve)) // 关闭独立后端替身。
  } // 结束资源清理。
}) // 结束一次浏览器操作闭环。
