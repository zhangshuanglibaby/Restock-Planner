// 第一步：显式启用时创建独立 PostgreSQL 容器，并通过真实 FastAPI 与浏览器验证两个数据批次。
import assert from 'node:assert/strict' // 只检查页面可观察结果及真实接口返回。
import { spawn } from 'node:child_process' // 启动数据库、迁移、后端与前端进程。
import { randomBytes } from 'node:crypto' // 为一次性容器生成全新口令及签名密钥。
import { existsSync } from 'node:fs' // 浏览器和 Python 缺失时跳过，而不伪称验收通过。
import { createServer, request as httpRequest } from 'node:http' // 转发同源代理的 Host 以匹配测试随机端口。
import { readFile } from 'node:fs/promises' // 从项目的构造夹具读取四份真实 CSV。
import { fileURLToPath } from 'node:url' // 获取前后端项目目录的稳定绝对路径。
import test from 'node:test' // 与其他浏览器验收使用同一执行器。
import { workbookFromTemplate, uploadWorkbook } from './workbook-fixture.mjs'
import { chromium } from 'playwright-core' // 使用真正的 Chrome 表单操作。
const root = fileURLToPath(new URL('../..', import.meta.url)) // 脚本和示例文件路径均相对项目根目录。
const admin = fileURLToPath(new URL('..', import.meta.url)) // Vite 必须在 admin 工作目录运行。
const serverDir = fileURLToPath(new URL('../../server/', import.meta.url)) // FastAPI 必须在 server 工作目录运行。
const browserPath = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 沿用项目其他浏览器用例的 Chrome 路径。
const enabled = process.env.TEST_LIVE_IMPORTS === '1' && existsSync(browserPath) && existsSync(`${serverDir}/.venv/bin/python`) // 需要显式选择这项独立容器验收。
const suite = enabled ? test : test.skip // 默认 npm test 不创建数据库或修改现有开发环境。

function execute(command, args, options = {}) { // 对一次性迁移和容器操作设定有限等待时间。
  return new Promise((resolve, reject) => { // 只把命令是否成功交给调用方，不输出环境或敏感内容。
    const child = spawn(command, args, { ...options, stdio: ['ignore', 'pipe', 'pipe'] }) // 密钥只通过环境传递，不放在参数里。
    let stdout = '' // 仅用于读取 Docker 分配的容器或端口信息。
    child.stdout.on('data', (chunk) => { stdout += chunk.toString() }) // 保存可公开的标准输出。
    child.stderr.on('data', () => {}) // 不回显可能含连接地址的敏感错误日志。
    const timeout = setTimeout(() => child.kill('SIGKILL'), 45000) // 防止服务启动故障挂起测试。
    child.on('error', () => { clearTimeout(timeout); reject(new Error(`${command} 无法启动`)) }) // 不把凭证写入异常文本。
    child.on('close', (code) => { clearTimeout(timeout); code === 0 ? resolve(stdout.trim()) : reject(new Error(`${command} 执行失败（退出码 ${code}）`)) }) // 失败保留可诊断退出码。
  }) // 结束命令等待。
} // 结束短任务进程封装。
async function waitFor(predicate, timeoutMs = 15000) { // 有界等待容器、API 和 Vue 页面就绪。
  const start = Date.now() // 使用墙钟限制启动尝试。
  while (Date.now() - start < timeoutMs) { // 每轮检查真实服务响应。
    try { const value = await predicate(); if (value) return value } catch { /* 启动中连接失败属于预期状态。 */ } // 只接受实际健康结果。
    await new Promise((resolve) => setTimeout(resolve, 150)) // 释放事件循环避免忙等待。
  } // 结束等待范围。
  throw new Error('独立服务启动超时') // 不把未启动服务当作测试成功。
} // 结束就绪检查。
async function upload(page, folder) {
  const template = await page.evaluate(async () => { const response = await fetch('/api/import-batches/workbook/template'); if (!response.ok) throw new Error('模板下载失败'); return Array.from(new Uint8Array(await response.arrayBuffer())) })
  const workbook = await workbookFromTemplate(`${serverDir}/.venv/bin/python`, Buffer.from(template), `${root}/server/examples/boundaries/${folder}`)
  await uploadWorkbook(page, workbook)
}
suite('真实后端独立数据库：两批 Excel 预检导入与历史切换', { timeout: 120000 }, async () => { // 此测试绝不触碰已有开发库的指针。
  const suffix = randomBytes(6).toString('hex') // 容器名称只用于本次独立验收。
  const container = `replenishment-imports-${suffix}` // 记录仅允许清理的新容器名称。
  const password = randomBytes(32).toString('hex') // 新数据库口令仅驻留本测试进程内存。
  const secret = randomBytes(48).toString('hex') // 新服务签名密钥不继承开发环境。
  const dockerEnv = { ...process.env, POSTGRES_PASSWORD: password } // Docker CLI 通过环境变量传入新口令。
  const children = [] // 跟踪自己创建的两个服务子进程。
  let browser // 浏览器在 finally 中回收。
  let bridge // 请求桥只转发至本次服务。
  let created = false // 仅成功创建容器才允许清理它。
  try { // 任一步失败仍关闭所有一次性资源。
    await execute('docker', ['run', '--detach', '--rm', '--name', container, '--env', 'POSTGRES_USER=isolated_admin', '--env', 'POSTGRES_DB=isolated_imports', '--env', 'POSTGRES_PASSWORD', '--publish', '127.0.0.1::5432', 'pgvector/pgvector:pg16'], { env: dockerEnv }) // 新容器和自动分配端口绝不复用开发卷。
    created = true // 从这里开始可以明确清理本次容器。
    await waitFor(async () => { try { await execute('docker', ['exec', container, 'pg_isready', '-U', 'isolated_admin', '-d', 'isolated_imports']); return true } catch { return false } }, 30000) // 临时容器没有 Compose 健康检查，改用真实 PostgreSQL 探针。
    const binding = await execute('docker', ['port', container, '5432/tcp']) // 读取 Docker 为隔离容器分配的本机端口。
    const dbPort = Number(binding.match(/:(\d+)$/)?.[1]) // 仅使用容器返回的监听端口。
    assert.ok(Number.isInteger(dbPort) && dbPort > 0) // 拒绝不确定的数据库地址。
    const backendPort = await new Promise((resolve) => { const socket = createServer(); socket.listen(0, '127.0.0.1', () => { const value = socket.address().port; socket.close(() => resolve(value)) }) }) // 为隔离 FastAPI 分配端口。
    const environment = { ...process.env, APP_DATABASE_URL: `postgresql+psycopg://isolated_admin:${password}@127.0.0.1:${dbPort}/isolated_imports`, APP_SESSION_SECRET: secret } // 覆盖所有现有数据库及签名配置。
    await execute(`${serverDir}/.venv/bin/alembic`, ['-c', `${serverDir}/alembic.ini`, 'upgrade', 'head'], { cwd: serverDir, env: environment }) // 只在新容器执行真实迁移。
    await execute(`${serverDir}/.venv/bin/python`, ['-m', 'app.seed'], { cwd: serverDir, env: environment }) // 新库初始化本地演示账号。
    const upstream = spawn(`${serverDir}/.venv/bin/uvicorn`, ['app.main:app', '--host', '127.0.0.1', '--port', String(backendPort)], { cwd: serverDir, env: { ...environment, APP_TRUSTED_ORIGINS: 'http://127.0.0.1:8000' }, stdio: ['ignore', 'pipe', 'pipe'] }) // 启动只连接隔离库的真实 API。
    children.push(upstream) // 只清理自己启动的后端。
    await waitFor(async () => (await fetch(`http://127.0.0.1:${backendPort}/api/auth/me`)).status === 401) // 匿名状态表明服务已就绪。
    let address = '' // 页面 Origin 在 Vite 端口分配后确定。
    bridge = createServer((incoming, outgoing) => { // 测试代理仅修正 Vite 当前配置中固定的 Host 5173。
      const headers = { ...incoming.headers, host: new URL(address).host } // 后端检查的 Host 与真实浏览器 Origin 保持一致。
      const forwarded = httpRequest({ hostname: '127.0.0.1', port: backendPort, path: incoming.url, method: incoming.method, headers }, (response) => { outgoing.writeHead(response.statusCode, response.headers); response.pipe(outgoing) }) // 其它请求和响应原样传递至真实 FastAPI。
      forwarded.on('error', () => { outgoing.writeHead(502); outgoing.end() }) // 后端不可用时直接失败。
      incoming.pipe(forwarded) // 转发实际浏览器上传的 multipart 字节流。
    }) // 结束短生命周期同源桥。
    await new Promise((resolve) => bridge.listen(0, '127.0.0.1', resolve)) // 只监听本机随机端口。
    const bridgePort = bridge.address().port // Vite 代理指向测试桥而非已有 8000 后端。
    const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: admin, env: { ...process.env, VITE_API_TARGET: `http://127.0.0.1:${bridgePort}`, VITE_TEST_PORT: '0' }, stdio: ['ignore', 'pipe', 'pipe'] }) // 启动独立 Vue 页面。
    children.push(vite) // 只清理本次前端服务。
    let logs = '' // 仅解析 Vite 的本地启动 URL。
    vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 捕获随机端口。
    vite.stderr.on('data', () => {}) // 不把任何代理诊断写到验收输出。
    address = await waitFor(() => logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0]) // 需要真实可访问页面地址。
    upstream.kill() // 重新启动同一服务以加入明确的真实前端 Origin。
    if (upstream.exitCode === null && upstream.signalCode === null) await new Promise((resolve) => upstream.once('close', resolve)) // 已退出则不再等待错过的 close 事件。
    const api = spawn(`${serverDir}/.venv/bin/uvicorn`, ['app.main:app', '--host', '127.0.0.1', '--port', String(backendPort)], { cwd: serverDir, env: { ...environment, APP_TRUSTED_ORIGINS: address.slice(0, -1) }, stdio: ['ignore', 'pipe', 'pipe'] }) // 只信任实际的本地随机前端来源。
    children.push(api) // 记录重新启动的真实后端。
    await waitFor(async () => (await fetch(`http://127.0.0.1:${backendPort}/api/auth/me`)).status === 401) // 确保 API 已重新就绪。
    browser = await chromium.launch({ executablePath: browserPath, headless: true }) // 启动真正的浏览器。
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } }) // 同时覆盖窄屏导入页面。
    const pageErrors = [] // 只收集异常类型，不输出可能包含敏感值的堆栈。
    page.on('pageerror', (error) => { pageErrors.push(error.name) }) // Vue 渲染错误应与测试失败一起定位。
    page.on('console', (entry) => { if (entry.type() === 'error') pageErrors.push('console-error') }) // 仅保存级别，不记录浏览器请求正文。
    await page.goto(`${address}imports`) // 从受保护页面检查登录流程。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 空白会话必须先登录。
    await page.getByRole('textbox', { name: '账号' }).fill('admin') // 仅使用隔离库中新建的演示账号。
    await page.locator('input[name="password"]').fill('123456') // 仅演示环境种子账号，不是开发库账号。
    await page.getByRole('button', { name: '登录' }).click() // 实际取得后端签名 cookie 和 CSRF。
    await page.getByRole('heading', { name: '导入补货数据' }).waitFor() // 登录后返回原目标。
    const templateDownload = page.waitForEvent('download')
    await page.getByRole('button', { name: '下载 Excel 模板' }).click()
    const templateFile = await templateDownload
    assert.equal(templateFile.suggestedFilename(), 'import-template.xlsx')
    assert.equal((await readFile(await templateFile.path())).subarray(0, 2).toString(), 'PK') // 下载真实后端生成的 XLSX 而非错误页面。
    await page.getByLabel('批次名称').fill('隔离批次一') // 第一批名称清楚区分于现有数据。
    await page.getByLabel('数据基准日').fill('2026-11-19') // 与 T16 样例销售窗口一致。
    assert.equal(await page.getByLabel('安全天数').count(), 0) // 新版运营表单不可填写安全天数。
    await upload(page, 'T16') // 第一批从 T16 快照读取四份文件。
    const firstValidation = page.waitForResponse((response) => response.url().endsWith('/api/import-batches/workbook/validate')) // 等待真实服务返回预检结果以定位协议故障。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 调用真实后端无副作用预检。
    const validationResponse = await firstValidation // 区分请求失败与 CSV 自身无效。
    const validationBody = await validationResponse.json() // 只读取测试夹具产生的预检结构。
    assert.equal(validationResponse.status(), 200, `预检 HTTP 状态：${validationResponse.status()}，错误码：${validationBody.error?.code ?? '无'}`) // 失败时不输出账号和数据库秘密。
    assert.equal(validationBody.data?.valid, true, `阻断字段：${validationBody.data?.issues?.map((item) => `${item.file}:${item.row}:${item.field}:${item.code}`).join(',') ?? '无'}`) // 仅报告构造数据的字段定位。
    await page.getByRole('button', { name: '确认导入' }).waitFor({ state: 'visible' }) // 等待页面消费 API 结果。
    const visibleStatus = await page.locator('[role="status"]').allTextContents() // 只读取状态文本，不读取表单、cookie 或上传内容。
    const submitEnabled = await page.getByRole('button', { name: '确认导入' }).isEnabled() // 服务端通过后按钮应可用。
    assert.ok(submitEnabled, `预检已通过但导入按钮未启用；状态：${visibleStatus.join(' / ')}；页面异常：${pageErrors.join(',') || '无'}`) // 精确定位 Vue 可见状态。
    assert.ok(visibleStatus.some((text) => text.includes('检查通过')), `预检状态文本不匹配；状态：${visibleStatus.join(' / ')}；页面异常：${pageErrors.join(',') || '无'}`) // 直接核对可见状态，避免宽泛文字匹配命中其他节点。
    await page.getByRole('button', { name: '确认导入' }).click() // 再次发送全部文件供服务端复检及原子入库。
    await page.getByRole('status').filter({ hasText: '已经成功导入' }).first().waitFor() // 页面以真实成功状态确认。
    await page.getByRole('link', { name: '补货工作台', exact: true }).click() // 当前批次列表应能读取旧快照 SKU。
    await page.getByText('DEMO-BASE').waitFor() // 第一个批次真实包含业务编号。
    await page.getByRole('link', { name: '数据导入' }).click() // 返回原输入并准备第二批。
    await page.getByLabel('批次名称').fill('隔离批次二') // 返回导入页时组件重新挂载，需重新填写完整批次信息。
    await page.getByLabel('数据基准日').fill('2026-11-19') // 第二批表单不能沿用第一批已卸载的日期。
    assert.equal(await page.getByLabel('安全天数').count(), 0) // 第二批仍按新版三项元数据上传。
    await upload(page, 'T16/new') // 第二批同名 SKU 的库存数据来自 T16/new。
    const secondValidation = page.waitForResponse((response) => response.url().endsWith('/api/import-batches/workbook/validate')) // 第二批必须得到本次真实预检响应。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 对新文件再次真实预检。
    const secondResponse = await secondValidation // 确认网络请求确已完成。
    const secondBody = await secondResponse.json() // 只读取构造夹具的定位信息。
    assert.equal(secondResponse.status(), 200, `第二批预检 HTTP ${secondResponse.status()}，错误码 ${secondBody.error?.code ?? '无'}`) // 分离请求失败与数据问题。
    assert.equal(secondBody.data?.valid, true, `第二批阻断字段：${secondBody.data?.issues?.map((item) => `${item.file}:${item.row}:${item.field}:${item.code}`).join(',') ?? '无'}`) // 失败时给出文件和字段。
    await page.getByRole('button', { name: '确认导入' }).waitFor({ state: 'visible' }) // 页面应展示新预检结果。
    const secondStatuses = await page.locator('[role="status"]').allTextContents() // 检查 Vue 文本而非读取原始文件。
    assert.ok(secondStatuses.some((text) => text.includes('检查通过')), `第二批状态：${secondStatuses.join(' / ')}；页面异常：${pageErrors.join(',') || '无'}`) // 明确显示是否有旧结果覆盖。
    await page.getByRole('button', { name: '确认导入' }).click() // 新批次在数据库中独立写入。
    await page.getByRole('status').filter({ hasText: '已经成功导入' }).first().waitFor() // 新批次自动成为当前。
    const list = await page.evaluate(async () => (await (await fetch('/api/import-batches?page=1&page_size=20')).json()).data) // 从真实接口读取两个不同 ID。
    assert.equal(list.items.length, 2) // 独立数据库只存在本次成功创建的两个批次。
    assert.notEqual(list.items[0].id, list.items[1].id) // 同名 SKU 不等于同一数据批次。
    assert.equal(list.current_batch_id, list.items[0].id) // 第二次导入自动切到新批次。
    assert.equal(Object.hasOwn(list.items[0].record_counts, 'in_transit.csv'), false) // 四表导入不产生在途统计。
    const firstId = list.items[1].id // 保存旧批次真实编号。
    const secondId = list.items[0].id // 保存新批次真实编号。
    await page.getByRole('link', { name: '补货工作台', exact: true }).click() // 查看第二批列表。
    await page.getByText('DEMO-BASE').waitFor() // 同 SKU 在新批次正常显示。
    const first = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus?page=1&page_size=20`)).json()).data.items[0], firstId) // 从旧批次读取其真实计算。
    const second = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus?page=1&page_size=20`)).json()).data.items[0], secondId) // 从新批次读取其真实计算。
    assert.equal(first.sku_code, second.sku_code) // 跨批次使用相同 SKU 编号。
    assert.notEqual(first.inventory_units, second.inventory_units) // 两批库存使用真实后端字段保持各自独立。
    await page.getByRole('link', { name: '数据导入' }).click() // 通过页面执行历史切换。
    await page.getByRole('row', { name: /隔离批次一/ }).getByRole('button', { name: '切换' }).click() // 调用真实受保护切换接口。
    await page.getByRole('heading', { name: '补货工作台' }).waitFor() // 切换成功退出导入页的旧上下文。
    const switched = await page.evaluate(async () => (await (await fetch('/api/import-batches?page=1&page_size=20')).json()).data) // 核验真实指针已切回旧批次。
    assert.equal(switched.current_batch_id, firstId) // 当前指针不再是第二批。
    assert.ok(await page.getByText('隔离批次一').count()) // 顶部展示所选旧快照名称。
    assert.ok(await page.getByText('2026-11-19').count()) // 当前快照基准日可见。
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) // 手机屏幕无整页横向溢出。
    await page.goto(`${address}batches/${firstId}/skus/DEMO-BASE`) // 用真实后端的旧批次决策进入复核详情。
    await page.getByText('SKU DEMO-BASE ·').waitFor() // 复核只属于 URL 所指向的批次和 SKU。
    const beforeReview = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus/DEMO-BASE`)).json()).data, firstId) // 保存前记下库存和系统建议。
    assert.equal(beforeReview.rule_version, '5') // 三列供应商模板选择交期算法。
    assert.equal(beforeReview.stock_days, 7)
    assert.equal(beforeReview.target_days, beforeReview.lead_time_days + 7) // 目标期只等于供应商交期。
    assert.equal(typeof beforeReview.recommendation_units, 'number') // 任意基准日确定参考量才能确认或调整。
    await page.getByRole('button', { name: '确认参考量并保存' }).click() // 真实浏览器提交预填最终量。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 真实保存记录和时间返回后才反馈成功。
    await page.getByLabel('最终补货量（件）').fill('0') // v4 的唯一最终量输入允许零。
    assert.equal(await page.getByLabel('复核备注').count(), 1) // 调整数值时备注仍为选填。
    await page.getByRole('button', { name: '保存调整' }).click() // 无备注调整也须持久记录。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 等待第二次真实保存。
    await page.reload() // 验证刷新页面也能取回持久历史。
    await page.getByText('SKU DEMO-BASE ·').waitFor() // 重新加载详情。
    const afterReview = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus/DEMO-BASE`)).json()).data, firstId) // 实际后端再次返回完整证据。
    assert.equal(afterReview.review_history.length, 2) // 确认与调整均持久保存而非覆盖。
    assert.equal(afterReview.latest_review.final_units, 0) // 最新记录确为用户调整结果。
    assert.equal(afterReview.latest_review.original_units, beforeReview.recommendation_units) // 原值来自服务端重算，前端没有伪造。
    assert.equal(afterReview.inventory_units, beforeReview.inventory_units) // 复核不改变可售库存。
    assert.equal(Object.hasOwn(afterReview, 'transit_items'), false) // 新版决策接口不携带在途记录。
    const reviewCount = afterReview.review_history.length // 占位按钮不得产生采购或额外复核记录。
    assert.ok(await page.getByText('通知采购系统', { exact: false }).count()) // 页面仅展示尚未接入的采购通知状态，不提供可点击按钮。
    const afterNotice = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus/DEMO-BASE`)).json()).data, firstId) // 仅用于读取持久状态。
    assert.equal(afterNotice.review_history.length, reviewCount) // 点击不新增记录。
    assert.equal(await page.getByText('已通知').count(), 0) // 界面不会冒称已通知采购。
    await page.goto(`${address}imports`) // 第三批使用项目构造的 T09 缺销售行夹具核对已知在售日推定零销量。
    await page.getByLabel('批次名称').fill('隔离核查批次') // 每次导入明确新批次。
    await page.getByLabel('数据基准日').fill('2026-11-19') // 与 T09 销售窗口对应。
    assert.equal(await page.getByLabel('安全天数').count(), 0) // 第三批不引入历史安全天数。
    await upload(page, 'T09') // 浏览器上传六天实录、八天在售缺行的真实文件。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 服务端验证全部四张工作表。
    await page.getByText('检查通过', { exact: false }).first().waitFor() // 只在真实预检通过后入库。
    await page.getByRole('button', { name: '确认导入' }).click() // 后端生成新的独立批次。
    await page.getByRole('status').filter({ hasText: '已经成功导入' }).first().waitFor() // 确认真实入库。
    const third = await page.evaluate(async () => (await (await fetch('/api/import-batches?page=1&page_size=20')).json()).data.items[0].id) // 从真实接口获取新批次 ID。
    await page.goto(`${address}batches/${third}/skus/DEMO-BASE`) // 打开已知首售日但仅六天有原始销售行的 SKU。
    await page.getByText('SKU DEMO-BASE ·').waitFor() // 等待后端决策返回。
    const dated = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus/DEMO-BASE`)).json()).data, third) // 回读真实服务端逐日证据。
    assert.equal(dated.start_sale_date, '2026-11-06') // 工作簿保留 SKU 声明的开始在售日。
    assert.equal(dated.recorded_days, 6) // 原始销售行仍只有六天。
    assert.equal(dated.missing_days, 8) // 八个在售日没有原始销售行。
    assert.equal(dated.valid_days, 14) // 已知在售日的缺行推定零销量并计入分母。
    assert.equal(dated.sales_items.filter((item) => item.inferred_zero).length, 8) // 推定零日与实录销量明确区分。
    assert.equal(dated.average_daily_units_raw, '6/7') // 日均使用十二件除以十四有效日的原始精度。
    assert.equal(dated.rule_version, '5') // 第三批沿用交期目标规则。
    assert.equal(dated.stock_days, 7)
    assert.equal(dated.target_days, 13)
    assert.equal(dated.recommendation_units, 4)
    assert.equal(dated.risk, '需要补货')
    assert.equal(dated.warnings.some((item) => item.code === 'INSUFFICIENT_VALID_DAYS'), false) // 有首售日时不按六条记录误报样本不足。
    await page.getByText('8 天推定零销量', { exact: false }).waitFor() // 页面展示后端零销量推定证据。
    await page.getByRole('button', { name: '确认参考量并保存' }).click() // 有效参考量经真实复核接口保存。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 等待后端持久记录。
    const confirmed = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus/DEMO-BASE`)).json()).data, third) // 回读真实持久状态。
    assert.equal(confirmed.latest_review.action, 'confirm') // 有确定建议走确认而非待补数据路径。
    assert.equal(confirmed.latest_review.original_units, 4) // v5 默认备货天数对应的参考量保存为四件。
    assert.equal(confirmed.latest_review.final_units, 4) // 未改动的最终补货量与参考量相等。
    await page.goto(`${address}reviews`) // 从真实会话进入新复核记录页。
    await page.getByRole('row', { name: /DEMO-BASE/ }).waitFor() // 默认当前批次是刚导入的已确认批次。
    assert.ok(await page.getByRole('row', { name: /DEMO-BASE/ }).getByText('4', { exact: true }).count()) // v5 非零参考量不能显示为缺失符号。
    await page.getByLabel('批次', { exact: true }).selectOption(String(firstId)) // 等待 URL 与真实筛选结果同步后再选历史行。
    await page.waitForURL((url) => url.searchParams.get('batch') === String(firstId)) // 路由筛选已经提交。
    await page.getByRole('row', { name: /DEMO-BASE/ }).filter({ has: page.locator(`a[href^="/batches/${firstId}/skus/DEMO-BASE?"]`) }).first().waitFor() // 不复用旧批次切换前同名 SKU 行。
    const historic = page.getByRole('row', { name: /DEMO-BASE/ }).filter({ has: page.locator(`a[href^="/batches/${firstId}/skus/DEMO-BASE?"]`) }).first() // 历史行必须绑定第一批。
    assert.equal(new URL(await historic.getByRole('link', { name: '查看详情' }).getAttribute('href'), address).pathname, `/batches/${firstId}/skus/DEMO-BASE`) // 返回地址可带筛选查询，但批次路径必须属于第一批。
    await page.getByLabel('处理结果').selectOption('adjust') // 后端按调整动作过滤已保存复核。
    await page.waitForURL((url) => url.searchParams.get('action') === 'adjust') // 等待 URL 筛选完成。
    await historic.waitFor() // 第一批调整行仍在筛选结果中。
    const liveDownload = page.waitForEvent('download') // 真实 Chrome 会保存来自真实 FastAPI 的 CSV。
    await page.getByRole('button', { name: '导出复核结果' }).click() // 导出当前筛选的全部持久结果。
    const file = await liveDownload // 确认真实附件而不是页面生成的空文件。
    const csv = await readFile(await file.path(), 'utf8') // 读取浏览器实际下载的 CSV 字节。
    assert.ok(csv.startsWith('﻿批次ID,SKU,动作')) // 后端 BOM 与列名均保持完整。
    assert.ok(csv.includes(`${firstId},DEMO-BASE,adjust,`)) // 导出只包含旧批次的调整记录。
    assert.ok(!csv.includes(`${third},DEMO-BASE,confirm,`)) // 第三批的确认不混入旧批筛选。
    await historic.getByRole('link', { name: '查看详情' }).click() // 从旧批历史跳转时沿用记录自己的复合键。
    await page.waitForURL(new RegExp(`/batches/${firstId}/skus/DEMO-BASE`)) // 当前全局指针虽不同，历史详情 URL 仍指第一批。
  } finally { // 无论断言失败还是成功都释放自己创建的资源。
    await browser?.close() // 先关闭真实 Chrome。
    for (const child of children.reverse()) { if (child.exitCode === null && child.signalCode === null) { const closed = new Promise((resolve) => child.once('close', resolve)); child.kill(); await closed } } // 只等待仍在运行的本轮子进程，避免错过已发生的 close。
    if (bridge) await new Promise((resolve) => bridge.close(resolve)) // 清理仅本轮使用的同源请求桥。
    if (created) await execute('docker', ['stop', container]).catch(() => {}) // 只停止使用随机名称创建的临时容器；--rm 自动删除它。
  } // 结束隔离资源清理。
}) // 结束真实后端两批次浏览器验收。
