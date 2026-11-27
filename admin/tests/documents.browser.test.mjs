// 真实浏览器与受控 HTTP 服务验证 .md 上传、自动索引、旧版隔离和失败重试。
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { createServer } from 'node:http'
import test from 'node:test'
import { chromium } from 'playwright-core'

const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const suite = existsSync(chrome) ? test : test.skip
const envelope = (data, meta = {}) => ({ data, meta: { request_id: 'documents-browser', ...meta } })

suite('业务资料：上传 .md、自动索引、刷新恢复和失败重试', { timeout: 90000 }, async () => {
  let authenticated = false
  let failSave = false
  const csrfHeaders = []
  let retryCalls = 0
  let uploadCalls = 0
  let documents = [{ id: 1, category: 'replenishment_policy', title: '补货政策', text_version: 1, active_index_version: 1, index_status: 'updated', index_error: null, updated_at: '2026-11-20T10:00:00Z', created_at: '2026-11-20T10:00:00Z', content: '# 原政策\n仅旧版关键词' }]
  let task = null // 始终驻留在服务端，刷新浏览器不会重置任务。
  let nextStatus = null // 测试控制后台任务的推进时机，不让浏览器伪造索引状态。
  const queue = () => {
    task = { id: (task?.id ?? 0) + 1, status: 'queued', error: null, document_count: documents.length, completed_count: 0, created_at: '2026-11-20T12:30:00Z', finished_at: null }
    for (const row of documents) if (row.index_status !== 'updated') row.index_status = 'queued'
  }
  const backend = createServer(async (request, response) => {
    const url = new URL(request.url, 'http://127.0.0.1')
    const send = (status, payload, cookie = false) => { response.writeHead(status, { 'Content-Type': 'application/json', ...(cookie ? { 'Set-Cookie': 'session=docs-test; HttpOnly; SameSite=Lax; Path=/' } : {}) }); response.end(JSON.stringify(payload)) }
    const error = (status, code, message) => send(status, { error: { code, message }, request_id: 'documents-browser' })
    const valid = authenticated && (request.headers.cookie ?? '').includes('session=docs-test')
    if (request.method === 'POST' && url.pathname === '/api/auth/login') {
      let raw = ''
      for await (const chunk of request) raw += chunk
      if (JSON.parse(raw).password !== 'valid-pass') { error(401, 'UNAUTHORIZED', '账号或密码错误'); return }
      authenticated = true
      send(200, envelope({ id: 1, username: 'maintainer', role: 'admin', csrf_token: 'csrf-docs' }), true)
      return
    }
    if (url.pathname === '/api/auth/me') { if (!valid) { error(401, 'UNAUTHORIZED', '请先登录'); return } send(200, envelope({ id: 1, username: 'maintainer', role: 'admin', csrf_token: 'csrf-docs' })); return }
    if (!valid) { error(401, 'UNAUTHORIZED', '请先登录'); return }
    if (request.method !== 'GET') { csrfHeaders.push(request.headers['x-csrf-token']); if (request.headers['x-csrf-token'] !== 'csrf-docs') { error(403, 'CSRF_INVALID', '防伪验证失败'); return } }
    if (url.pathname === '/api/import-batches') { send(200, envelope({ items: [], current_batch_id: null }, { page: 1, page_size: 100, total: 0 })); return }
    if (url.pathname === '/api/documents' && request.method === 'GET') {
      const page = Number(url.searchParams.get('page') ?? 1)
      const size = Number(url.searchParams.get('page_size') ?? 20)
      assert.equal(size, 5, '资料目录每页只请求五份资料')
      send(200, envelope({ items: documents.slice((page - 1) * size, page * size).map(({ content, ...row }) => row) }, { page, page_size: size, total: documents.length }))
      return
    }
    if (url.pathname === '/api/documents/upload' && request.method === 'POST') {
      uploadCalls++
      assert.match(request.headers['content-type'] ?? '', /^multipart\/form-data; boundary=/)
      const chunks = []
      for await (const chunk of request) chunks.push(chunk)
      const multipart = Buffer.concat(chunks).toString('utf8')
      assert.match(multipart, /Content-Disposition: form-data; name="file"; filename="size-rules\.md"/)
      assert.match(multipart, /# 尺码规则\n新版尺码关键词/)
      const created = { id: documents.length + 1, category: 'general', title: 'size-rules', content: '# 尺码规则\n新版尺码关键词', text_version: 1, active_index_version: null, index_status: 'queued', index_error: null, created_at: '2026-11-20T13:00:00Z', updated_at: '2026-11-20T13:00:00Z' }
      documents = [created, ...documents]
      queue() // 上传落盘后服务端自动排队，前端无需另发手动重建请求。
      send(200, envelope(created))
      return
    }
    const match = url.pathname.match(/^\/api\/documents\/(\d+)$/)
    if (match) {
      const row = documents.find((item) => item.id === Number(match[1]))
      if (!row) { error(404, 'DOCUMENT_NOT_FOUND', '资料不存在'); return }
      if (request.method === 'GET') { send(200, envelope(row)); return }
      if (request.method === 'PUT') {
        let raw = ''
        for await (const chunk of request) raw += chunk
        if (failSave) { failSave = false; error(503, 'STORAGE_UNAVAILABLE', '正文暂无法保存'); return }
        const input = JSON.parse(raw)
        assert.deepEqual(Object.keys(input), ['content'])
        if (input.content !== row.content) { row.content = input.content; row.text_version++; row.updated_at = '2026-11-20T12:00:00Z'; row.index_status = 'queued'; row.index_error = null; queue() }
        send(200, envelope(row))
        return
      }
    }
    if (url.pathname === '/api/documents/reindex' && request.method === 'POST') {
      retryCalls++
      assert.equal(task?.status, 'failed', '手动重试只能在索引失败后发出')
      for (const row of documents) if (row.index_status === 'failed') { row.index_status = 'queued'; row.index_error = null }
      queue()
      send(200, envelope(task))
      return
    }
    if (url.pathname === '/api/documents/reindex/current' && request.method === 'GET') {
      if (task && nextStatus) {
        task.status = nextStatus
        if (nextStatus === 'building') { task.completed_count = 1; for (const row of documents) if (row.index_status === 'queued') row.index_status = 'building' }
        if (nextStatus === 'failed') { task.error = '向量模型暂不可用'; task.finished_at = '2026-11-20T12:35:00Z'; for (const row of documents) if (row.index_status === 'building') { row.index_status = 'failed'; row.index_error = task.error } }
        if (nextStatus === 'updated') { task.completed_count = task.document_count; task.finished_at = '2026-11-20T12:40:00Z'; for (const row of documents) if (row.index_status !== 'updated') { row.index_status = 'updated'; row.active_index_version = row.text_version; row.index_error = null } }
        nextStatus = null
      }
      send(200, envelope(task))
      return
    }
    if (url.pathname === '/api/documents/search' && request.method === 'GET') {
      const phrase = url.searchParams.get('q') ?? ''
      // 即便持有旧版指针，只要当前正文已修改或构建失败，该资料也不能被检索。
      const hits = documents.filter((row) => row.index_status === 'updated' && row.active_index_version === row.text_version && row.content.includes(phrase)).map((row) => ({ document_id: row.id, title: row.title, heading: row.title, position: 0, content: row.content, text_version: row.text_version, index_version: row.active_index_version }))
      send(200, envelope({ status: hits.length ? 'ok' : 'no_evidence', items: hits }))
      return
    }
    error(404, 'NOT_FOUND', '未找到接口')
  })
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve))
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_TEST_PORT: '0', VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}` }, stdio: ['ignore', 'pipe', 'pipe'] })
  let logs = ''
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() })
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() })
  let browser
  try {
    const started = Date.now()
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50))
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0]
    assert.ok(address, `Vite 启动失败：${logs}`)
    browser = await chromium.launch({ executablePath: chrome, headless: true })
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
    await page.goto(`${address}documents/1`)
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor()
    assert.equal(new URL(page.url()).searchParams.get('redirect'), '/documents/1')
    assert.equal(csrfHeaders.length, 0)
    await page.getByRole('textbox', { name: '账号' }).fill('maintainer')
    await page.locator('input[name="password"]').fill('valid-pass')
    await page.getByRole('button', { name: '登录' }).click()
    await page.getByRole('heading', { name: '补货政策' }).waitFor()
    await page.getByText('当前 AI 使用已激活的第 1 版索引').waitFor()
    assert.equal(await page.getByRole('group', { name: '资料类别筛选' }).count(), 0)
    const editor = page.getByRole('textbox', { name: 'Markdown 正文', exact: true })
    const idleRequests = []
    const onIdleRequest = (request) => {
      const path = new URL(request.url()).pathname
      if (['/api/documents/reindex/current', '/api/documents', '/api/documents/1'].includes(path)) idleRequests.push(path)
    }
    page.on('request', onIdleRequest)
    await editor.evaluate((element) => { window.__idleEditor = element })
    await page.waitForTimeout(6500)
    page.off('request', onIdleRequest)
    assert.deepEqual(idleRequests, [], '无待处理任务时不应定时请求状态、列表或详情')
    assert.equal(await editor.evaluate((element) => element === window.__idleEditor), true, '空闲时编辑框不能被替换或闪烁')
    failSave = true
    await editor.fill('# 新政策\n新的检索关键词')
    await page.getByRole('button', { name: '保存正文' }).click()
    await page.getByText('正文暂无法保存').waitFor()
    assert.equal(await editor.inputValue(), '# 新政策\n新的检索关键词')
    assert.equal(documents[0].text_version, 1)
    await page.getByRole('button', { name: '重试保存' }).click()
    await page.getByText('正文已保存，系统正在自动建立索引。').waitFor()
    await page.getByText('资料已入队，正在等待自动建立索引', { exact: false }).waitFor()
    assert.equal(task?.status, 'queued')
    assert.equal(retryCalls, 0, '保存自动排队，不调用手动重建')
    assert.equal(documents[0].active_index_version, 1)
    await page.reload()
    await editor.waitFor()
    assert.equal(await editor.inputValue(), '# 新政策\n新的检索关键词')
    await page.getByText('资料已入队，正在等待自动建立索引', { exact: false }).waitFor()
    await page.getByText('此期间 AI 不会引用这份资料的旧版', { exact: false }).waitFor()
    await page.getByRole('textbox', { name: '检索词' }).fill('仅旧版关键词')
    await page.getByRole('button', { name: '检索已激活索引' }).click()
    await page.getByText('当前已激活索引没有可靠命中', { exact: false }).waitFor()
    nextStatus = 'building'
    await page.getByText('正在建立索引：已处理 1 / 1 份资料', { exact: false }).waitFor({ timeout: 15000 })
    assert.equal(documents[0].active_index_version, 1)
    nextStatus = 'failed'
    await page.getByText('向量模型暂不可用', { exact: false }).first().waitFor({ timeout: 15000 })
    assert.equal(documents[0].active_index_version, 1)
    await page.reload()
    await page.getByText('向量模型暂不可用', { exact: false }).first().waitFor()
    await page.getByRole('textbox', { name: '检索词' }).fill('仅旧版关键词')
    await page.getByRole('button', { name: '检索已激活索引' }).click()
    await page.getByText('当前已激活索引没有可靠命中', { exact: false }).waitFor()
    await page.getByRole('button', { name: '重试索引' }).click()
    await page.getByText('资料已入队，正在等待自动建立索引', { exact: false }).waitFor()
    assert.equal(retryCalls, 1)
    nextStatus = 'building'
    await page.getByText('正在建立索引：已处理 1 / 1 份资料', { exact: false }).waitFor({ timeout: 15000 })
    nextStatus = 'updated'
    await page.getByText('索引已自动建立并激活', { exact: false }).waitFor({ timeout: 15000 })
    await page.getByText('当前 AI 使用已激活的第 2 版索引').waitFor({ timeout: 15000 })
    assert.equal(documents[0].active_index_version, 2)
    await page.getByRole('textbox', { name: '检索词' }).fill('新的检索关键词')
    await page.getByRole('button', { name: '检索已激活索引' }).click()
    await page.locator('.documents-hits').getByText('文本第 2 版 · 索引第 2 版').waitFor()
    await page.getByRole('button', { name: '上传资料' }).click()
    assert.equal(await page.getByRole('textbox', { name: '资料标题' }).count(), 0, '上传不要求粘贴标题或正文')
    assert.equal(await page.getByRole('textbox', { name: '新资料 Markdown 正文' }).count(), 0)
    await page.getByRole('dialog', { name: '上传 Markdown 资料' }).getByLabel('选择 Markdown 文件').setInputFiles({ name: 'size-rules.md', mimeType: 'text/markdown', buffer: Buffer.from('# 尺码规则\n新版尺码关键词') })
    await page.getByRole('button', { name: '上传并自动建立索引' }).click()
    await page.getByRole('heading', { name: 'size-rules' }).waitFor()
    assert.ok(page.url().includes('/documents/2'))
    assert.equal(documents[0].title, 'size-rules')
    assert.equal(documents[0].category, 'general')
    assert.equal(documents[1].category, 'replenishment_policy')
    assert.equal(uploadCalls, 1)
    assert.equal(retryCalls, 1, '上传后无需手动重建')
    await page.getByText('资料已入队，正在等待自动建立索引', { exact: false }).waitFor()
    await page.reload()
    await page.getByRole('heading', { name: 'size-rules' }).waitFor()
    await page.getByText('资料已入队，正在等待自动建立索引', { exact: false }).waitFor()
    await page.locator('.doc-item.is-selected').waitFor()
    await page.evaluate(() => {
      window.__buildingDirectoryItem = document.querySelector('.doc-item.is-selected')
      window.__buildingEditor = document.querySelector('textarea[aria-label="Markdown 正文"]')
      window.__buildingScrollTop = window.__buildingEditor.scrollTop
    })
    nextStatus = 'building'
    await page.getByText('正在建立索引：已处理 1 / 2 份资料', { exact: false }).waitFor({ timeout: 15000 })
    assert.equal(await page.evaluate(() => document.querySelector('.doc-item.is-selected') === window.__buildingDirectoryItem && document.querySelector('textarea[aria-label="Markdown 正文"]') === window.__buildingEditor), true, '构建进度刷新不得替换目录项或正文编辑框')
    const processing = page.locator('.doc-item.is-selected .doc-item-progress')
    await processing.getByText('正在构建索引', { exact: false }).waitFor()
    assert.equal(await processing.locator('.is-spinning').count(), 1, '目录项应有旋转的处理中图标')
    const processingStyle = await processing.evaluate((element) => ({ color: getComputedStyle(element).color, animation: getComputedStyle(element.querySelector('.is-spinning')).animationName }))
    assert.equal(processingStyle.color, 'rgb(107, 128, 117)', '处理中描述应弱化为灰色')
    assert.match(processingStyle.animation, /^doc-index-spin/, '构建中图标应持续旋转')
    nextStatus = 'updated'
    await page.getByText('索引已自动建立并激活', { exact: false }).waitFor({ timeout: 15000 })
    await page.getByText('当前 AI 使用已激活的第 1 版索引').waitFor({ timeout: 15000 })
    assert.equal(await page.evaluate(() => document.querySelector('.doc-item.is-selected') === window.__buildingDirectoryItem && document.querySelector('textarea[aria-label="Markdown 正文"]') === window.__buildingEditor && window.__buildingEditor.scrollTop === window.__buildingScrollTop), true, '完成状态刷新不得闪烁或重置正文阅读位置')
    await page.locator('.doc-item.is-selected .doc-item-progress').getByText('索引已更新').waitFor()
    assert.equal(await page.locator('.doc-item.is-selected .doc-item-progress .is-spinning').count(), 0, '完成后不再旋转')
    await page.getByRole('textbox', { name: '检索词' }).fill('新版尺码关键词')
    await page.getByRole('button', { name: '检索已激活索引' }).click()
    await page.locator('.documents-hits').getByText('文本第 1 版 · 索引第 1 版').waitFor()
    assert.ok(csrfHeaders.every((value) => value === 'csrf-docs'))
    authenticated = false
    await page.reload()
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor()
    assert.equal(await page.getByRole('button', { name: '重试索引' }).count(), 0)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  } finally {
    await browser?.close()
    if (vite.exitCode === null && vite.signalCode === null) { const closed = new Promise((resolve) => vite.once('close', resolve)); vite.kill(); await closed }
    await new Promise((resolve) => backend.close(resolve))
  }
})
