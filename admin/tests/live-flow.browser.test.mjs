// 第一步：显式启用后用独立数据库、真实 FastAPI、真实 Chrome 和本地模型替身走完整业务闭环。
import assert from 'node:assert/strict' // 核对可见页面与后端持久接口的一致性。
import { spawn } from 'node:child_process' // 只启动本轮隔离服务与数据库迁移。
import { randomBytes } from 'node:crypto' // 每次运行都生成独立容器名、数据库密码及会话密钥。
import { existsSync } from 'node:fs' // 缺少必需运行程序时明确跳过。
import { mkdtemp, readFile, rm } from 'node:fs/promises' // 原文存入本轮临时目录，结束后清理。
import { createServer, request as httpRequest } from 'node:http' // 本地模型替身与修正 Vite 代理的 Host。
import { join } from 'node:path' // 用安全路径拼接本轮独立目录。
import { homedir } from 'node:os' // 系统临时目录可能是软链，因此选择当前用户主目录。
import { fileURLToPath } from 'node:url' // 项目文件路径与运行位置无关。
import test from 'node:test' // 默认 npm test 不创建额外数据库。
import { workbookFromTemplate, uploadWorkbook } from './workbook-fixture.mjs'
import { chromium } from 'playwright-core' // 真实浏览器完成登录、表单、问答与下载。
const root = fileURLToPath(new URL('../..', import.meta.url)) // 仅从项目已存在的构造夹具读取数据。
const admin = fileURLToPath(new URL('..', import.meta.url)) // Vite 在前端项目目录执行。
const serverDir = fileURLToPath(new URL('../../server/', import.meta.url)) // FastAPI 在后端包目录执行。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 与既有浏览器测试共用本机 Chrome。
const suite = process.env.TEST_LIVE_FLOW === '1' && existsSync(chrome) && existsSync(`${serverDir}/.venv/bin/python`) ? test : test.skip // 必须主动选择真实后端测试。

function execute(command, args, options = {}) { // 密钥只走环境，错误输出不泄漏数据库连接字符串。
  return new Promise((resolve, reject) => { // 限制启动时间以免资源长期占用。
    const child = spawn(command, args, { ...options, stdio: ['ignore', 'pipe', 'pipe'] }) // 捕获 Docker 端口但不回显后端日志。
    let stdout = '' // 成功时只读取命令的标准输出。
    child.stdout.on('data', (chunk) => { stdout += chunk.toString() }) // 端口查询结果不含秘密。
    child.stderr.on('data', () => {}) // 故障原文可能含凭据，故不打印。
    const timer = setTimeout(() => child.kill('SIGKILL'), 45000) // 每条同步命令均有限时。
    child.on('error', () => { clearTimeout(timer); reject(new Error(`${command} 无法启动`)) }) // 只给命令类别。
    child.on('close', (code) => { clearTimeout(timer); code === 0 ? resolve(stdout.trim()) : reject(new Error(`${command} 退出码 ${code}`)) }) // 用退出码定位问题。
  }) // 结束进程等待。
} // 结束一次性命令封装。
async function waitFor(check, timeout = 20000) { // 服务启动与索引完成均只允许有限轮询。
  const start = Date.now() // 用时间上限避免无终止循环。
  while (Date.now() - start < timeout) { // 只接受真实检查返回的成功值。
    try { const value = await check(); if (value) return value } catch { /* 启动中的连接失败不算运行通过。 */ } // 启动过程中暂时未响应可重试。
    await new Promise((resolve) => setTimeout(resolve, 150)) // 释放事件循环供后台服务运行。
  } // 结束有界等待。
  throw new Error('独立服务或索引启动超时') // 超时显式失败。
} // 结束有界就绪判断。
async function upload(page) {
  const template = await page.evaluate(async () => { const response = await fetch('/api/import-batches/workbook/template'); if (!response.ok) throw new Error('模板下载失败'); return Array.from(new Uint8Array(await response.arrayBuffer())) })
  const workbook = await workbookFromTemplate(`${serverDir}/.venv/bin/python`, Buffer.from(template), `${root}/server/examples/boundaries/T16`)
  await uploadWorkbook(page, workbook)
}
suite('真实后端独立数据库：完整浏览器流程与本地模型替身', { timeout: 150000 }, async () => { // 本测试不访问真实火山引擎或开发库。
  const suffix = randomBytes(6).toString('hex') // 本轮独立资源名不与现有环境相撞。
  const container = `replenishment-flow-${suffix}` // 只清理自己创建的容器。
  const password = randomBytes(32).toString('hex') // 数据库口令只存本进程内存。
  const secret = randomBytes(48).toString('hex') // 签名密钥不复用开发环境。
  const knowledge = await mkdtemp(join(homedir(), '.replenishment-knowledge-')) // 后端拒绝软链父目录，使用用户主目录下的一次性资料目录。
  const children = [] // 跟踪本轮启动的 Vite 和 FastAPI。
  let model // 模型 HTTP 替身在 finally 中关闭。
  let bridge // Vite 到真实 API 的同源转发桥。
  let browser // 浏览器和下载在 finally 中关闭。
  let created = false // Docker 创建成功后才可 stop。
  let address = '' // 待 Vite 启动后才知道真实 Origin。
  const vector = [1, ...Array(1023).fill(0)] // 1024 维非零向量供真实 pgvector 距离查询。
  try { // 不论断言成败都回收本轮资源。
    model = createServer(async (request, response) => { // 两种模型端点只在本机返回兼容的协议。
      let body = '' // 校验 FastAPI 确实提交了模型请求。
      for await (const chunk of request) body += chunk // 消耗真实 POST 内容。
      const input = JSON.parse(body) // 非 JSON 的第三方请求不能误当成功。
      assert.equal(request.headers.authorization, 'Bearer local-test-key') // 适配器将私有配置置于授权头。
      if (request.url === '/embedding') { // 模拟火山文本向量响应形状。
        assert.equal(input.dimensions, 1024) // 维度必须与 pgvector 表一致。
        assert.equal(input.input[0].type, 'text') // 输入必须是多模态文本块。
        response.writeHead(200, { 'Content-Type': 'application/json' }); response.end(JSON.stringify({ data: { embedding: vector } })); return // 返回合法非零向量。
      } // 结束向量接口。
      if (request.url === '/chat') { // 模拟兼容聊天补全的标准 SSE。
        assert.equal(input.stream, true) // 真实服务必须请求流式回答。
        response.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8' }) // 被测适配器仍负责解析与校验。
        response.write('data: {"choices":[{"delta":{"content":"已核对当前补货建议与资料依据。"},"finish_reason":null}]}\n\n') // 不写入任何测试固定的经营数值。
        response.write('data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n') // 只有 stop 才算模型完成。
        response.end('data: [DONE]\n\n'); return // 明确终止第三方流。
      } // 结束聊天接口。
      response.writeHead(404); response.end() // 未定义端点不能被默默满足。
    }) // 结束仅本机可访问的模型替身。
    await new Promise((resolve) => model.listen(0, '127.0.0.1', resolve)) // 模型服务不监听公网。
    await execute('docker', ['run', '--detach', '--rm', '--name', container, '--env', 'POSTGRES_USER=flow_admin', '--env', 'POSTGRES_DB=isolated_flow', '--env', 'POSTGRES_PASSWORD', '--publish', '127.0.0.1::5432', 'pgvector/pgvector:pg16'], { env: { ...process.env, POSTGRES_PASSWORD: password } }) // 无卷的一次性数据库。
    created = true // 后续仅 stop 本轮创建的容器。
    await waitFor(async () => { try { await execute('docker', ['exec', container, 'pg_isready', '-U', 'flow_admin', '-d', 'isolated_flow']); return true } catch { return false } }, 30000) // 真正等待隔离数据库就绪。
    const binding = await execute('docker', ['port', container, '5432/tcp']) // 获取本次随机监听端口。
    const dbPort = Number(binding.match(/:(\d+)$/)?.[1]) // 不能假定开发数据库端口。
    assert.ok(Number.isInteger(dbPort) && dbPort > 0) // 未取得独立端口时拒绝继续。
    const apiPort = await new Promise((resolve) => { const socket = createServer(); socket.listen(0, '127.0.0.1', () => { const port = socket.address().port; socket.close(() => resolve(port)) }) }) // 分配空闲 FastAPI 端口。
    const environment = { ...process.env, APP_DATABASE_URL: `postgresql+psycopg://flow_admin:${password}@127.0.0.1:${dbPort}/isolated_flow`, APP_SESSION_SECRET: secret, APP_DOCUMENT_DIR: knowledge, APP_EMBEDDING_URL: `http://127.0.0.1:${model.address().port}/embedding`, APP_EMBEDDING_MODEL: 'local-embedding', APP_EMBEDDING_API_KEY: 'local-test-key', APP_EMBEDDING_DIMENSIONS: '1024', APP_CHAT_URL: `http://127.0.0.1:${model.address().port}/chat`, APP_CHAT_MODEL: 'local-chat', APP_CHAT_API_KEY: 'local-test-key' } // 覆盖 .env 的真实供应商配置，绝不外联。
    await execute(`${serverDir}/.venv/bin/alembic`, ['-c', `${serverDir}/alembic.ini`, 'upgrade', 'head'], { cwd: serverDir, env: environment }) // 在独立容器执行真实数据库迁移。
    await execute(`${serverDir}/.venv/bin/python`, ['-m', 'app.seed'], { cwd: serverDir, env: environment }) // 只在本轮独立库建立演示账号。
    bridge = createServer((incoming, outgoing) => { // Vite 固定 Host 的代理需在此修正为实际浏览器 Origin。
      const headers = { ...incoming.headers, host: new URL(address).host } // 服务端严格核对 Origin 与 Host。
      const forwarded = httpRequest({ hostname: '127.0.0.1', port: apiPort, path: incoming.url, method: incoming.method, headers }, (result) => { outgoing.writeHead(result.statusCode, result.headers); result.pipe(outgoing) }) // 流与下载均直接透传真实 FastAPI。
      forwarded.on('error', () => { if (!outgoing.headersSent) outgoing.writeHead(502); outgoing.end() }) // API 故障不伪装成功。
      incoming.pipe(forwarded) // multipart 和 SSE 均保留原始 HTTP 字节。
    }) // 结束同源桥。
    await new Promise((resolve) => bridge.listen(0, '127.0.0.1', resolve)) // 仅本地随机端口。
    const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: admin, env: { ...process.env, VITE_API_TARGET: `http://127.0.0.1:${bridge.address().port}`, VITE_TEST_PORT: '0' }, stdio: ['ignore', 'pipe', 'pipe'] }) // 页面使用完整前端源代码。
    children.push(vite) // 结束时仅关闭本次前端进程。
    let logs = '' // Vite 标准输出只用于解析端口。
    vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 不记录请求正文。
    vite.stderr.on('data', () => {}) // 不回显可能带地址的代理错误。
    address = await waitFor(() => logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0]) // 根据实际页面端口配置后端可信来源。
    const api = spawn(`${serverDir}/.venv/bin/uvicorn`, ['app.main:app', '--host', '127.0.0.1', '--port', String(apiPort)], { cwd: serverDir, env: { ...environment, APP_TRUSTED_ORIGINS: address.slice(0, -1) }, stdio: ['ignore', 'pipe', 'pipe'] }) // 后端只访问隔离库和本地模型。
    children.push(api) // API 崩溃或用例失败也负责终止。
    api.stdout.on('data', () => {}) // 避免子进程输出管道阻塞。
    api.stderr.on('data', () => {}) // 不回显环境配置或第三方调用诊断。
    await waitFor(async () => (await fetch(`http://127.0.0.1:${apiPort}/api/auth/me`)).status === 401) // 匿名 401 表示真实 API 已就绪。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 新浏览器没有既存登录 cookie。
    const page = await browser.newPage({ acceptDownloads: true, viewport: { width: 1280, height: 900 } }) // 同一浏览器会话走完整流程。
    await page.goto(`${address}imports`) // 从未登录的受保护页面开始。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 路由守卫必须要求登录。
    await page.getByRole('textbox', { name: '账号' }).fill('admin') // 仅使用本轮数据库的本地种子账号。
    await page.locator('input[name="password"]').fill('123456') // 不调用开发数据库凭据。
    await page.getByRole('button', { name: '登录' }).click() // 真实 FastAPI 签发 HttpOnly cookie。
    await page.getByRole('heading', { name: '导入补货数据' }).waitFor() // 成功后回到原目标。
    await page.getByLabel('批次名称').fill('模型联调隔离批次') // 批次名称来自操作者的表单。
    await page.getByLabel('数据基准日').fill('2026-11-19') // T16 夹具与此日期对应。
    assert.equal(await page.getByLabel('安全天数').count(), 0) // 新版运营导入不输入旧版安全天数。
    await upload(page) // 真实上传四份 CSV 而非静态前端样例。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 先完成无副作用的后端校验。
    await page.getByRole('status').filter({ hasText: '检查通过' }).waitFor() // 预检通过不代表已经入库。
    await page.getByRole('button', { name: '确认导入' }).click() // 后端重新校验并原子写入。
    await page.getByRole('status').filter({ hasText: '已经成功导入' }).first().waitFor() // 确认正式导入已提交。
    const batches = await page.evaluate(async () => (await (await fetch('/api/import-batches?page=1&page_size=20')).json()).data) // 读取同一浏览器会话下真实批次 ID。
    const batchId = batches.current_batch_id // 后续 URI 不能写死数据库序列。
    assert.equal(batches.items.length, 1) // 独立空库只出现本次导入。
    await page.getByRole('link', { name: '补货工作台', exact: true }).click() // 列表从真实计算接口获取风险。
    await page.getByRole('row', { name: /DEMO-BASE/ }).waitFor() // CSV 中同一 SKU 进入业务工作台。
    await page.getByRole('row', { name: /DEMO-BASE/ }).getByRole('link', { name: '查看详情' }).click() // 打开实际批次绑定的决策详情。
    await page.getByText('SKU DEMO-BASE ·').waitFor() // 真实库存、销量及建议由 FastAPI 返回。
    const detail = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus/DEMO-BASE`)).json()).data, batchId) // 保存后端计算结果用于精确比对。
    assert.equal(detail.rule_version, '5') // 三列供应商模板生成交期规则批次。
    assert.equal(detail.stock_days, 7)
    assert.equal(detail.target_days, 13)
    assert.equal(detail.recommendation_units, 18)
    await page.getByRole('link', { name: '业务资料' }).click() // 文档先经页面真实上传接口创建。
    await page.getByRole('button', { name: '上传资料' }).click() // 不直接修改后端原文文件。
    await page.getByRole('dialog', { name: '上传 Markdown 资料' }).getByLabel('选择 Markdown 文件').setInputFiles({ name: '隔离补货政策.md', mimeType: 'text/markdown', buffer: Buffer.from('# 交期规则\n交期规则旧版必须核对库存。') }) // 文件名作为标题，旧引用来自真实上传内容。
    await page.getByRole('button', { name: '上传并自动建立索引' }).click() // 后端持久保存文档第一个版本并自动排队。
    await page.getByRole('heading', { name: '隔离补货政策' }).waitFor() // 页面已进入服务端给定的文档详情。
    const documentId = Number(new URL(page.url()).pathname.split('/').at(-1)) // 从真实详情 URL 取得文档 ID。
    await page.getByText('索引已自动建立并激活', { exact: false }).waitFor({ timeout: 20000 }) // 仅实际完成后才继续提问。
    await page.goto(`${address}batches/${batchId}/skus/DEMO-BASE`) // 用相同批次与 SKU 问答。
    await page.getByText('SKU DEMO-BASE ·').waitFor() // AI 展示与左侧规则证据互不阻塞。
    await page.getByRole('textbox', { name: '提问' }).fill('交期规则如何核对库存') // 相关词使真实混合检索命中旧版。
    await page.getByRole('button', { name: '发送问题' }).click() // 浏览器经 cookie 与 CSRF 发起 POST SSE。
    await page.getByText('已核对当前补货建议与资料依据。').waitFor({ timeout: 20000 }) // 只有后端记录完成才显示正式回答。
    await page.getByText('交期规则旧版必须核对库存。').waitFor() // 引用来自已激活原文而非模型伪造。
    await page.getByRole('button', { name: '确认参考量并保存' }).click() // AI 完成后仍由人类提交预填的最终量。
    await page.getByText('已保存复核记录', { exact: false }).waitFor() // 新增持久历史，不改写库存。
    await page.getByRole('link', { name: '业务资料' }).click() // 回到资料页编辑正文。
    await page.getByRole('link', { name: '隔离补货政策' }).click() // 使用实际资料名称定位。
    await page.getByRole('textbox', { name: 'Markdown 正文', exact: true }).fill('# 交期规则\n交期规则新版必须核对供应商计划。') // 新片段取代旧片段但尚未激活。
    await page.getByRole('button', { name: '保存正文' }).click() // 真实编辑将资料状态改为待重建。
    await page.getByText('此期间 AI 不会引用这份资料的旧版', { exact: false }).waitFor() // 自动构建未完成时旧版不可继续检索。
    await page.getByText('索引已自动建立并激活', { exact: false }).waitFor({ timeout: 20000 }) // 后端真正激活第二版后继续。
    await page.waitForFunction(async (id) => { const document = (await (await fetch(`/api/documents/${id}`)).json()).data; return document.active_index_version === 2 }, documentId, { timeout: 20000 }) // 页面可能暂留上次成功提示，须等真实接口激活第二版。
    const activated = await page.evaluate(async (id) => (await (await fetch(`/api/documents/${id}`)).json()).data, documentId) // 从真实接口确认激活版本。
    assert.equal(activated.active_index_version, 2) // 第二版确已持久激活而非沿用旧提示。
    await page.goto(`${address}batches/${batchId}/skus/DEMO-BASE`) // 刷新组件和后端历史。
    await page.getByText('SKU DEMO-BASE ·').waitFor() // 同一业务对象历史可读。
    await page.getByText('交期规则旧版必须核对库存。').waitFor() // 重建没有改写旧消息的引用。
    await page.getByRole('textbox', { name: '提问' }).fill('交期规则如何核对供应商计划') // 新问题命中更新后的正文。
    await page.getByRole('button', { name: '发送问题' }).click() // 后端重新检索已激活第二版。
    await page.getByText('交期规则新版必须核对供应商计划。').waitFor({ timeout: 20000 }) // 新回答引用必须变化。
    const history = await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus/DEMO-BASE/conversations?page=1&page_size=20`)).json()).data.items, batchId) // 验证服务端永久记录而非浏览器临时展示。
    assert.equal(history.length, 2) // 两轮完成问答均被追加保存。
    assert.equal(history[0].references.find((item) => item.document_id === documentId)?.index_version, 2) // 新回答引用新版。
    assert.equal(history[1].references.find((item) => item.document_id === documentId)?.index_version, 1) // 旧回答仍保留旧版。
    await page.getByRole('link', { name: '复核记录' }).click() // 查询服务器保存的人工确认。
    await page.getByRole('row', { name: /DEMO-BASE/ }).waitFor() // 当前批次复核可回看。
    const downloadReady = page.waitForEvent('download') // 真正等待 Chrome 下载。
    await page.getByRole('button', { name: '导出复核结果' }).click() // 只导出服务端持久记录。
    const download = await downloadReady // 浏览器取得真实响应文件。
    const csv = await readFile(await download.path(), 'utf8') // 核对实际下载字节而非页面自造。
    assert.ok(csv.startsWith('﻿批次ID,SKU,动作')) // UTF-8 BOM 与后端列头均完整。
    assert.ok(csv.includes(`${batchId},DEMO-BASE,confirm,18,18,`)) // 导出与 v4 真实交期参考量一致。
    assert.equal((await page.evaluate(async (id) => (await (await fetch(`/api/batches/${id}/skus/DEMO-BASE`)).json()).data, batchId)).inventory_units, detail.inventory_units) // 复核与对话都没有修改库存。
  } finally { // 只清理本轮创建的临时资源。
    await browser?.close() // 浏览器和在途 SSE 先关闭。
    for (const child of children.reverse()) { if (child.exitCode === null && child.signalCode === null) { const closed = new Promise((resolve) => child.once('close', resolve)); child.kill(); await closed } } // 仅等待本轮仍存活的进程。
    if (bridge) await new Promise((resolve) => bridge.close(resolve)) // 停止本机转发桥。
    if (model) await new Promise((resolve) => model.close(resolve)) // 停止本轮模型替身。
    if (created) await execute('docker', ['stop', container]).catch(() => {}) // 仅停止随机命名的无卷容器。
    await rm(knowledge, { recursive: true, force: true }) // 删除本轮新建资料原文目录。
  } // 结束隔离资源释放。
}) // 完成可重复的真实接口＋本地模型自动化闭环。
