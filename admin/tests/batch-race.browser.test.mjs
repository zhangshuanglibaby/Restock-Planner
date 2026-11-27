// 第一步：真实浏览器验证批次读取竞态，旧响应不能覆盖服务端已确认的写入。
import assert from 'node:assert/strict' // 核对页面批次信息、列表和网络请求的批次归属。
import { spawn } from 'node:child_process' // 启动与正式开发相同的 Vite 页面。
import { existsSync } from 'node:fs' // 浏览器缺席时明确跳过。
import { createServer } from 'node:http' // 使用可控制响应先后次序的本地接口。
import test from 'node:test' // 沿用项目测试运行器。
import { chromium } from 'playwright-core' // 真正操作表单和批次选择器。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 与其他浏览器检查保持一致。
const suite = existsSync(chrome) ? test : test.skip // 无 Chrome 不冒充完成。
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) // 给迟到响应留出可观察时间。
const ok = (data, meta = {}) => ({ data, meta: { request_id: 'batch-race', ...meta } }) // 按真实接口封装返回体。
const files = { // 第二步：用四份 CSV 让导入确实走上传接口。
  'skus.csv': 'sku_code,style_code,style_name,color,size,supplier_code,sale_status,start_sale_date\nRACE,STYLE,竞态款,黑,M,S,normal,2026-11-19\n', // 每批同一 SKU 有独立快照。
  'daily_sales.csv': 'sku_code,sale_date,sold_units,stockout\nRACE,2026-11-19,2,false\n', // 销量仅作浏览器上传数据。
  'inventory.csv': 'sku_code,available_units\nRACE,8\n', // 导入请求实际上传库存文件。
  'suppliers.csv': 'supplier_code,supplier_name,lead_time_days\nS,供应商,6\n', // 供应商有交期。
} // 结束 CSV 输入。
async function withBrowser(run, initialTwo = false) { // 每个场景独立运行，不复用页面或进程状态。
  const batches = [{ id: 1, name: '旧批次', as_of_date: '2026-11-19', imported_at: '2026-11-20T10:00:00Z', sku_count: 1, record_counts: {} }] // 起点由服务端持有。
  if (initialTwo) batches.push({ id: 2, name: '新批次', as_of_date: '2026-11-19', imported_at: '2026-11-20T11:00:00Z', sku_count: 1, record_counts: {} }) // 超时场景需预置可切换的历史批次。
  const observed = [] // 记录 SKU 和复核查询选择的真实批次。
  let pointer = 1 // 服务端当前指针与前端缓存分别存在。
  let hold = false // 下一个 GET 在读取旧指针后延迟发送。
  let release // 测试明确放行迟到的旧快照。
  let captured // 测试等待旧 GET 已被服务器收到。
  let capture = new Promise((resolve) => { captured = resolve }) // 消除响应尚未捕获时直接放行的竞态。
  let timeoutSwitch = false // 单独模拟服务端提交成功但客户端请求超时。
  const reply = (res, status, data) => { if (!res.destroyed) { res.writeHead(status, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(data)) } } // 关闭连接时安全跳过响应。
  const backend = createServer(async (req, res) => { // 仅模拟验收所需公开端点。
    const url = new URL(req.url, 'http://127.0.0.1') // 读取真实浏览器发送的路径和参数。
    if (url.pathname === '/api/auth/me') { reply(res, 200, ok({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf' })); return } // 恢复演示会话。
    if (url.pathname === '/api/import-batches' && req.method === 'GET') { // 历史读取在发送之前固定当时的旧快照。
      const snapshot = ok({ items: batches.map((batch) => ({ ...batch, is_current: batch.id === pointer })), current_batch_id: pointer }, { page: 1, page_size: 100, total: batches.length }) // 明确旧响应不因后续写入自动变化。
      if (hold) { hold = false; captured(); await new Promise((resolve) => { release = resolve }) } // 只有本轮选定的旧 GET 悬挂。
      reply(res, 200, snapshot); return // 放行时发送可能过期的服务器快照。
    } // 结束批次读取。
    if (url.pathname === '/api/import-batches/workbook/inspect' && req.method === 'POST') { reply(res, 200, ok({ as_of_date: '2026-11-19', issues: [] })); return }
    if (url.pathname === '/api/import-batches/workbook/validate' && req.method === 'POST') { for await (const chunk of req) void chunk; reply(res, 200, ok({ valid: true, files: {}, issues: [] })); return } // 预检无副作用。
    if (url.pathname === '/api/import-batches/workbook' && req.method === 'POST') { // 正式导入产生新当前批次。
      let content = ''; for await (const chunk of req) content += chunk.toString() // 浏览器必须上传实际选中的文件。
      assert.ok(content.includes('name="workbook"; filename="import.xlsx"')) // 确保工作簿确实经过 multipart。
      const id = batches.length + 1 // 新批次 ID 由服务器分配。
      batches.push({ id, name: '新批次', as_of_date: '2026-11-19', imported_at: '2026-11-20T11:00:00Z', sku_count: 1, record_counts: {} }) // 新快照可供头部与工作台查到。
      pointer = id // 导入成功自动切换指针。
      reply(res, 200, ok({ batch_id: id, current_batch_id: id, files: {} })); return // 客户端必须即时接纳确认的 ID。
    } // 结束正式导入。
    if (url.pathname === '/api/import-batches/current' && req.method === 'PUT') { // 历史切换由服务器决定。
      let content = ''; for await (const chunk of req) content += chunk // 读取目标批次。
      pointer = JSON.parse(content).batch_id // 提交到真实服务端状态。
      if (timeoutSwitch) { await pause(10500); reply(res, 200, ok({ current_batch_id: pointer })); return } // 客户端十秒超时后须重新核对指针。
      reply(res, 200, ok({ current_batch_id: pointer })); return // 正常确认不受旧 GET 影响。
    } // 结束切换请求。
    const list = url.pathname.match(/^\/api\/batches\/(\d+)\/skus$/) // 工作台明确指定批次。
    if (list) { const id = Number(list[1]); observed.push(`sku:${id}`); reply(res, 200, ok({ batch_id: id, as_of_date: '2026-11-19', items: [{ sku_code: `RACE-${id}`, style_code: 'STYLE', style_name: `批次${id}`, color: '黑', size: 'M', supplier_code: 'S', inventory_units: 8, average_daily_units_display: 2, coverage_days_display: '约 4 天', lead_time_days: 6, recommendation_units: 10, risk: '存在断货风险', review_status: '待处理', warnings: [] }] }, { page: 1, page_size: 20, total: 1 })); return } // 使不同批次在页面可区分。
    if (url.pathname === '/api/reviews') { observed.push(`reviews:${url.searchParams.get('batch_id')}`); reply(res, 200, ok({ items: [] }, { page: 1, page_size: 20, total: 0 })); return } // 观察复核页默认是否误查全部批次。
    reply(res, 404, { error: { code: 'NOT_FOUND', message: '接口不存在' }, request_id: 'batch-race' }) // 未知接口不伪造成功。
  }) // 结束受控接口。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 使用独立端口。
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_TEST_PORT: '0', VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}` }, stdio: ['ignore', 'pipe', 'pipe'] }) // 使用真实前端应用入口。
  let logs = '' // 从 Vite 输出取得本次页面地址。
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 记录本机 URL。
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 启动失败有诊断线索。
  let browser // 异常时仍然回收进程。
  try { // 等待 Vite 完成启动再访问浏览器。
    const started = Date.now() // 启动等待有上限。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await pause(50) // 避免连接尚未监听的端口。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 仅提取本次应用地址。
    assert.ok(address, `Vite 启动失败：${logs}`) // 启动失败不能冒充验收完成。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 启动真正的 Chrome。
    const page = await browser.newPage() // 一个场景共享浏览器上下文。
    await run({ page, address, observed, getPointer: () => pointer, delayNext: () => { capture = new Promise((resolve) => { captured = resolve }); hold = true; return capture }, release: () => release?.(), setTimeoutSwitch: () => { timeoutSwitch = true } }) // 把服务端控制点交给交互场景。
  } finally { // 即使断言失败也不得留下服务器。
    release?.() // 未完成的悬挂 GET 先放行。
    await browser?.close() // 关闭真实浏览器连接。
    if (vite.exitCode === null && vite.signalCode === null) { const closed = new Promise((resolve) => vite.once('close', resolve)); vite.kill(); await closed } // 回收 Vite 子进程。
    await new Promise((resolve) => backend.close(resolve)) // 回收本地替身接口。
  } // 结束清理。
} // 结束隔离浏览器辅助器。
suite('导入与切换后的迟到历史 GET 不回滚批次', { timeout: 50000 }, async () => { // 第三步：依次测试 POST 和 PUT 的服务端确认。
  await withBrowser(async ({ page, address, observed, getPointer, delayNext, release }) => { // 两轮竞态共享页面状态。
    await page.goto(`${address}workspace`) // 首先恢复旧批次。
    await page.getByRole('row', { name: /RACE-1/ }).waitFor() // 确认服务端旧快照已显示。
    const waitingImport = delayNext() // 把下一次历史读取固定为旧快照。
    await page.getByRole('link', { name: '数据导入' }).click() // 导入页挂载时查询历史。
    await waitingImport // 等到服务器确实捕获旧指针。
    await page.getByLabel('批次名称').fill('新批次') // 输入本次新快照。
    await page.getByLabel('数据基准日').fill('2026-11-19') // 满足上传基本校验。
    await page.getByLabel('选择 Excel 工作簿').setInputFiles({ name: 'import.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from(JSON.stringify(files)) }) // 单工作簿上传。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 预检不写指针。
    await page.getByText('检查通过', { exact: false }).first().waitFor() // 只在有效时开放导入。
    await page.getByRole('button', { name: '确认导入' }).click() // 在旧 GET 尚未返回时写入第二批。
    await page.getByRole('status').filter({ hasText: '已经成功导入' }).first().waitFor() // 以服务端成功为准。
    assert.equal(getPointer(), 2) // 服务端当前值已经改变。
    release() // 旧 GET 现在才迟到。
    await page.getByRole('row', { name: /新批次/ }).waitFor() // 新一代 GET 应补齐正确名称。
    await pause(300) // 等待旧响应尝试写入页面。
    assert.match(await page.getByRole('row', { name: /新批次/ }).innerText(), /当前批次/) // 历史行仍标记新批次，不能回滚到旧指针。
    await page.getByRole('link', { name: '补货工作台', exact: true }).click() // 查询业务列表。
    await page.getByRole('row', { name: /RACE-2/ }).waitFor() // 工作台必须绑定新批次。
    assert.equal(await page.getByRole('row', { name: /RACE-1/ }).count(), 0) // 旧快照行不混入。
    const waitingSwitch = delayNext() // 导入页下一次挂载又发起旧指针 GET。
    await page.getByRole('link', { name: '数据导入' }).click() // 读取批次二快照。
    await waitingSwitch // 确保 GET 在切换前被捕获。
    await page.getByRole('row', { name: /旧批次/ }).getByRole('button', { name: '切换' }).click() // PUT 把服务端指针切回批次一。
    await page.getByRole('row', { name: /RACE-1/ }).waitFor() // 导航回工作台时必须使用批次一。
    assert.equal(getPointer(), 1) // 服务器已确认切换。
    release() // 切换前的旧 GET 现在返回批次二。
    await pause(350) // 给旧响应尝试覆盖的时间。
    assert.match(await page.locator('.current-batch').innerText(), /旧批次/) // 工作台保持服务端切换成功的指针。
    await page.getByRole('link', { name: '复核记录' }).click() // 查询默认当前批次的复核记录。
    await page.getByRole('heading', { name: '复核记录' }).waitFor() // 等页面恢复批次。
    await page.waitForFunction(() => document.querySelector('[aria-label="批次"]')?.value === '1') // 复核默认批次同工作台一致。
    assert.equal(observed.at(-1), 'reviews:1') // 后端请求不误查旧或全部批次。
  }) // 结束正常写入竞态。
}) // 结束迟到 GET 验收。
suite('工作台批次切换超时后以服务器指针恢复', { timeout: 40000 }, async () => { // 第四步：已提交但未收到 PUT 响应时不能沿用旧选择。
  await withBrowser(async ({ page, address, getPointer, setTimeoutSwitch }) => { // 用页面选择触发真实客户端超时。
    await page.goto(`${address}workspace`) // 初始进入第一批。
    await page.getByRole('row', { name: /RACE-1/ }).waitFor() // 原始批次可见。
    setTimeoutSwitch() // 服务端先提交第二批、然后故意超过十秒才答复。
    await page.getByLabel('切换批次').selectOption('2') // 触发用户操作。
    await page.getByRole('row', { name: /RACE-2/ }).waitFor({ timeout: 16000 }) // 已提交的切换不应被错误信息遮住列表。
    assert.equal(getPointer(), 2) // 服务端确实完成了本次切换。
    assert.equal(await page.getByLabel('切换批次').inputValue(), '2') // 选择框与已提交结果一致。
    assert.match(await page.locator('.current-batch').innerText(), /新批次/) // 工作台也使用恢复的批次名称。
  }, true) // 结束超时恢复场景，预先提供两个批次。
}) // 结束工作台超时测试。
