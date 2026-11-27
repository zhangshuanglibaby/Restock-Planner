// 第一步：用真实 Chrome 操作详情表单，替身接口只持久化复核记录，不实现补货公式。
import assert from 'node:assert/strict' // 验证提交正文、历史和零副作用。
import { spawn } from 'node:child_process' // 启动当前真实 Vue 应用。
import { randomUUID } from 'node:crypto' // 模拟后端按幂等键保存记录。
import { existsSync } from 'node:fs' // Chrome 不可用时明确跳过。
import { createServer } from 'node:http' // 只替换服务端公开接口。
import test from 'node:test' // 使用项目现有测试执行器。
import { chromium } from 'playwright-core' // 实际点击按钮、刷新和检查页面。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 使用现有浏览器路径。
const suite = existsSync(chrome) ? test : test.skip // 没有浏览器不能宣称通过。
const ok = (data) => ({ data, meta: { request_id: 'review-browser' } }) // 接口成功封装。
const original = { S: 18, N: null, Z: 0 } // 三种由后端提供的建议值。
const histories = { S: [], N: [], Z: [] } // 同一浏览器会话的服务端持久历史。
const detail = (sku, stockDays = 7) => ({ batch_id: 1, sku_code: sku, as_of_date: '2026-11-19', rule_version: '5', style_code: 'ST', style_name: '测试款', color: '黑', size: 'M', sale_status: 'normal', supplier_code: 'SUP', supplier_name: '供应商', risk: sku === 'N' ? '需人工核查' : sku === 'Z' ? '库存充足' : '存在断货风险', inventory_units: sku === 'Z' ? 26 : sku === 'N' ? null : 8, coverage_days_display: sku === 'Z' ? '约 13 天' : sku === 'N' ? null : '约 4 天', sales_start_date: '2026-11-06', sales_end_date: '2026-11-19', recorded_days: 14, missing_days: 0, stockout_days: 0, valid_days: 14, total_sold_units: 28, sales_items: [], average_daily_units_raw: '2', average_daily_units_display: 2, lead_time_days: 6, stock_days: stockDays, target_days: 6 + stockDays, target_end_date: '2026-12-02', target_units_raw: String(2 * (6 + stockDays)), calculation: sku === 'N' ? null : `max(0, ceil(${2 * (6 + stockDays)} - ${sku === 'Z' ? 26 : 8}))`, recommendation_units: sku === 'N' ? null : Math.max(0, 2 * (6 + stockDays) - (sku === 'Z' ? 26 : 8)), warnings: sku === 'N' ? [{ code: 'MISSING_INVENTORY', message: '库存需核查' }] : [], latest_review: histories[sku][0] ?? null, review_history: [...histories[sku]] }) // 替身按所选天数提供服务端响应。
suite('详情复核：原样确认、调整、核查、重试和持久历史', { timeout: 90000 }, async () => { // 第二步：浏览器逐项验证公开行为。
  const posts = [] // 记录每个写请求以核对双击和正文。
  const calls = [] // 检查采购占位按钮不发任何请求。
  const seen = new Map() // 模拟服务端幂等键对同一请求的去重。
  let rejectNext = false // 注入一次服务端业务错误。
  let dropNext = false // 注入一次服务端已保存但响应丢失。
  const backend = createServer(async (request, response) => { // 所有请求都会计入网络观察。
    const url = new URL(request.url, 'http://127.0.0.1')
    const path = url.pathname // 解析 URL 但不猜测当前批次。
    calls.push(`${request.method} ${path}${request.method === 'GET' && path.includes('/skus/') ? url.search : ''}`) // 占位按钮前后对比全量 HTTP 请求。
    const send = (status, body) => { response.writeHead(status, { 'Content-Type': 'application/json' }); response.end(JSON.stringify(body)) } // 返回规范封装。
    if (path === '/api/auth/me') return send(200, ok({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf' })) // 会话恢复后才可写。
    if (path === '/api/import-batches') return send(200, ok({ items: [{ id: 1, name: '测试批次', as_of_date: '2026-11-19', is_current: true }], current_batch_id: 1 })) // 详情保持明确批次。
    const match = path.match(/^\/api\/batches\/(\d+)\/skus\/([^/]+)(\/reviews)?$/) // 限定同批次同 SKU 路径。
    if (!match || match[1] !== '1' || !Object.hasOwn(original, match[2])) return send(404, { error: { message: 'SKU 不存在' } }) // 未知接口不会伪成功。
    const sku = match[2] // URL 决定业务对象。
    if (!match[3] && request.method === 'GET') { const days = Number(url.searchParams.get('stock_days') ?? 7); if (!Number.isInteger(days) || days < 1 || days > 365) return send(422, { error: { message: '备货天数不合法' } }); return send(200, ok(detail(sku, days))) } // 详情每次从持久历史重新读取。
    if (!match[3] || request.method !== 'POST') return send(404, { error: { message: '接口不存在' } }) // 非复核写请求不允许。
    let raw = '' // 收集表单发送的原始 JSON。
    for await (const chunk of request) raw += chunk // 观察真实 HTTP 请求体。
    const body = JSON.parse(raw) // 校验前端没有伪造原建议量。
    const key = request.headers['idempotency-key'] // 读取浏览器真实幂等请求头。
    posts.push({ sku, body, key, csrf: request.headers['x-csrf-token'] }) // 保存供浏览器操作后断言。
    if (rejectNext) { rejectNext = false; return send(422, { error: { code: 'HTTP_ERROR', message: '后端拒绝：规则已更新' } }) } // 服务端错误需原文显示。
    if (!key || !request.headers['x-csrf-token'] || (sku !== 'N' && (!Number.isInteger(body.stock_days) || body.stock_days < 1 || body.stock_days > 365)) || Object.hasOwn(body, 'original_units') || Object.hasOwn(body, 'recommendation_units')) return send(422, { error: { message: '请求不合法' } }) // 无建议核查不依赖备货天数，其余复核仍需合法天数。
    const result = seen.get(key) ?? { id: randomUUID(), batch_id: 1, sku_code: sku, rule_version: '5', stock_days: body.stock_days, action: body.action, original_units: detail(sku, body.stock_days).recommendation_units, final_units: body.action === 'needs_data' ? null : body.final_units, reason: body.reason ?? null, operator_id: 1, created_at: new Date().toISOString() } // 原建议由服务端保存；v4 调整备注可选。
    if (!seen.has(key)) { seen.set(key, result); histories[sku].unshift(result) } // 同键重试不再新增记录。
    if (dropNext) { dropNext = false; response.destroy(); return } // 保存后断线，验证前端原键重试。
    await new Promise((resolve) => setTimeout(resolve, 120)) // 留出双击竞态窗口。
    return send(200, ok(result)) // 回传已保存的服务端记录。
  }) // 结束替身后端。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 使用隔离的随机端口。
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_TEST_PORT: '0', VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}` }, stdio: ['ignore', 'pipe', 'pipe'] }) // 启动真实前端而不是模拟组件。
  let logs = '' // 收集开发服务启动地址。
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 提取随机端口。
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 保留构建异常。
  let browser // 浏览器在 finally 中释放。
  try { // 不论断言是否失败都关闭服务。
    const started = Date.now() // 限定启动等待时间。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50)) // 等待页面监听。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 获取实际浏览器地址。
    assert.ok(address, `Vite 启动失败：${logs}`) // 不把启动失败当测试通过。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 使用真实 Chrome。
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } }) // 同时验收手机宽度。
    const open = async (sku) => { await page.goto(`${address}batches/1/skus/${sku}`); await page.getByText(`SKU ${sku} ·`).waitFor() } // 直接打开详情并等待当前 SKU。
    await open('S') // 有确定建议的页面。
    const confirm = page.getByRole('button', { name: '确认参考量并保存' }) // 旧版同样预填原始建议供确认。
    await confirm.evaluate((button) => { button.click(); button.click() }) // 同一事件循环内连续点击两次。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 等待服务端记录可见。
    assert.equal(posts.length, 1) // UI 同步锁防止双击发出两次写请求。
    assert.deepEqual(posts[0].body, { action: 'confirm', stock_days: 7, final_units: 18 }) // 单个最终量输入预填原建议，旧版提交明确最终量。
    assert.equal(posts[0].csrf, 'csrf') // 真实统一请求层附带 CSRF。
    assert.equal(histories.S.length, 1) // 服务器只有一条记录。
    await page.getByRole('heading', { name: '复核历史' }).waitFor() // 页面展示真实追加历史。
    await page.getByLabel('最终补货量（件）').fill('-1') // 单输入仍拒绝非法数量。
    await page.getByLabel('复核备注').fill('人工核对') // 有可选备注也不能越过数量校验。
    await page.getByRole('button', { name: '保存调整' }).click() // 非法输入不发送请求。
    await page.getByText('最终补货量必须为 0 至 2147483647 的整数').waitFor() // 负数被拒绝。
    assert.equal(posts.length, 1) // 非法数量不发请求。
    await page.getByLabel('最终补货量（件）').fill('18') // 相同量自动恢复确认动作。
    await page.getByRole('button', { name: '确认参考量并保存' }).waitFor() // 无需旧版单选框。
    await page.getByLabel('最终补货量（件）').fill('0') // 零是合法的人工调整量。
    await page.getByLabel('复核备注').fill('') // v4 调整备注可选，空白也可提交。
    rejectNext = true // 模拟服务端业务规则变更。
    await page.getByRole('button', { name: '保存调整' }).click() // 后端会返回真实 422。
    await page.getByText('后端拒绝：规则已更新').waitFor() // 不把服务端拒绝当作成功。
    assert.equal(histories.S.length, 1) // 被拒绝的请求不生成历史。
    dropNext = true // 下一次服务端先保存再断线。
    await page.getByRole('button', { name: '保存调整' }).click() // 用户主动重试被拒绝的动作。
    await page.getByRole('alert').filter({ hasText: /请求失败|服务不可用|保存失败/ }).waitFor() // 代理断线可能转换为 HTTP 500，界面仍须报告失败。
    const dropped = posts.at(-1) // 记录已写入的键。
    assert.deepEqual(dropped.body, { action: 'adjust', stock_days: 7, final_units: 0 }) // v4 无备注时不提交 reason 字段。
    await page.getByRole('button', { name: '保存调整' }).click() // 同样请求重试必须用同一个键。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 取得首次保存的结果。
    assert.equal(posts.at(-1).key, dropped.key) // 网络失败不换幂等键。
    assert.equal(histories.S.length, 2) // 旧确认与新调整均保留，重复请求未加记录。
    assert.equal(histories.S[0].final_units, 0) // 服务端回传最终量为零。
    await page.reload() // 返回页面后历史依然可查。
    await page.getByRole('heading', { name: '复核历史' }).waitFor() // 重新加载持久记录。
    assert.equal(await page.locator('.decision-history dd p').count(), 2) // 两条历史以紧凑文字行展示，不使用表格。
    const before = calls.length // 采购通知尚未接入，禁用占位入口没有副作用。
    const notice = page.locator('.review-procure') // 采购通知占位按钮保留名称但无处理逻辑。
    await notice.getByText('通知采购系统').waitFor() // 保留采购动作的可发现性。
    await notice.click() // 点击只验证不发请求，不伪造采购成功。
    await page.waitForTimeout(200) // 等待任何意外异步请求。
    assert.equal(calls.length, before) // 零 HTTP 请求。
    assert.equal(histories.S.length, 2) // 零采购或复核记录。
    assert.equal(await page.getByText('已通知').count(), 0) // 不产生虚构通知状态。
    await open('N') // 无建议 SKU。
    assert.equal(await page.getByRole('radio', { name: '接受系统建议' }).count(), 0) // 不能接受空建议。
    assert.equal(await page.getByLabel('最终补货量（件）').count(), 0) // 无确定建议不得提交虚构最终量。
    assert.equal(await page.locator('.decision-target').count(), 0)
    assert.equal(await page.getByLabel('备货天数（默认 7 天）').count(), 0)
    assert.equal(await page.locator('.decision-reference dt').filter({ hasText: '计算参数' }).count(), 0)
    assert.equal(await page.getByText('查看建议公式与精确计算依据').count(), 0)
    const beforeTemplates = posts.length
    for (const phrase of ['不补货（季末清仓）', '数据待补，暂缓判断', '标记有误']) {
      await page.locator('.review-note-templates').getByRole('button', { name: phrase }).click()
      assert.equal(await page.getByLabel('需核查备注').inputValue(), phrase)
      assert.equal(posts.length, beforeTemplates) // 点击短语只填表，不自动保存。
    }
    await page.getByRole('button', { name: '保存核查备注' }).click() // 明确提交后才发出 needs_data。
    await page.getByText('已保存复核记录', { exact: false }).waitFor()
    assert.deepEqual(posts.at(-1).body, { action: 'needs_data', reason: '标记有误' })
    assert.equal(histories.N[0].original_units, null)
    assert.equal(histories.N[0].final_units, null)
    await open('N') // 刷新表单，继续验证必填与自定义核查内容。
    await page.getByRole('button', { name: '保存核查备注' }).click() // 空备注被拦截。
    await page.getByText('请填写需核查备注').waitFor() // 必须解释核查内容。
    await page.getByLabel('需核查备注').fill('补齐库存记录') // 真正的人工备注。
    await page.getByRole('button', { name: '保存核查备注' }).click() // 仅提交 needs_data。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 服务端回传时间。
    assert.deepEqual(posts.at(-1).body, { action: 'needs_data', reason: '补齐库存记录' }) // 人工介入不向服务器传备货天数或任何数量。
    assert.equal(histories.N[0].original_units, null) // 原建议保持空值。
    assert.equal(histories.N[0].final_units, null) // 最终量也为空值。
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) // 窄屏表单与历史不导致整页滚动。
    await open('Z') // 确定的零建议不能误判为无建议。
    await page.getByLabel('最终补货量（件）').inputValue().then((value) => assert.equal(value, '0')) // 确定的零建议仍预填零且可确认。
    await open('S')
    await page.getByLabel('备货天数（默认 7 天）').fill('10')
    await page.getByText('24 件', { exact: true }).last().waitFor()
    assert.ok(calls.includes('GET /api/batches/1/skus/S?stock_days=10')) // 编辑后真实 GET 查询服务端。
    assert.equal(await page.getByLabel('最终补货量（件）').inputValue(), '24')
    await page.getByRole('button', { name: '确认参考量并保存' }).click()
    await page.getByText('已保存复核记录', { exact: false }).waitFor()
    assert.deepEqual(posts.at(-1).body, { action: 'confirm', stock_days: 10, final_units: 24 })
    assert.equal(histories.S[0].original_units, 24) // 复核记录保留所选天数对应的服务端建议。
  } finally { // 清理本次创建的浏览器与服务。
    await browser?.close() // 关闭 Chrome 及页面。
    if (vite.exitCode === null && vite.signalCode === null) { const closed = new Promise((resolve) => vite.once('close', resolve)); vite.kill(); await closed } // 只等待仍存活的进程。
    await new Promise((resolve) => backend.close(resolve)) // 释放后端随机端口。
  } // 结束资源回收。
}) // 结束详情浏览器验收。
