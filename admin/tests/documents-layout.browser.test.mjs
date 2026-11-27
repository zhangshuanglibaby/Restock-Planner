// 在真实 Chrome 中验证服务端分页与资料目录的桌面/窄屏布局。
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { createServer } from 'node:http'
import test from 'node:test'
import { chromium } from 'playwright-core'

const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const suite = existsSync(chrome) ? test : test.skip
const ok = (data, meta = {}) => ({ data, meta: { request_id: 'documents-layout-browser', ...meta } })
const documents = Array.from({ length: 6 }, (_, index) => ({
  id: index + 1,
  category: 'general',
  title: `测试资料 ${index + 1}`,
  content: `# 第 ${index + 1} 份资料\n独立的阅读正文 ${index + 1}`,
  text_version: 1,
  active_index_version: 1,
  index_status: 'updated',
  index_error: null,
  updated_at: '2026-11-20T10:00:00Z'
}))

suite('资料目录：五份分页、阅读与桌面/窄屏滚动边界', { timeout: 60000 }, async () => {
  const listRequests = []
  const detailRequests = []
  const backend = createServer((request, response) => {
    const url = new URL(request.url, 'http://127.0.0.1')
    const send = (status, payload) => {
      response.writeHead(status, { 'Content-Type': 'application/json' })
      response.end(JSON.stringify(payload))
    }
    if (request.method === 'GET' && url.pathname === '/api/auth/me') {
      send(200, ok({ id: 1, username: 'maintainer', role: 'admin', csrf_token: 'csrf-layout' }))
      return
    }
    if (request.method === 'GET' && url.pathname === '/api/import-batches') {
      send(200, ok({ items: [], current_batch_id: null }, { page: 1, page_size: 100, total: 0 }))
      return
    }
    if (request.method === 'GET' && url.pathname === '/api/documents') {
      const params = Object.fromEntries(url.searchParams)
      listRequests.push(params)
      const page = Number(params.page)
      const size = Number(params.page_size)
      send(200, ok({ items: documents.slice((page - 1) * size, page * size).map(({ content, ...row }) => row) }, { page, page_size: size, total: documents.length }))
      return
    }
    if (request.method === 'GET' && /^\/api\/documents\/\d+$/.test(url.pathname)) {
      const id = Number(url.pathname.split('/').at(-1))
      detailRequests.push(id)
      const document = documents.find((row) => row.id === id)
      send(document ? 200 : 404, document ? ok(document) : { error: { code: 'NOT_FOUND', message: '资料不存在' } })
      return
    }
    if (request.method === 'GET' && url.pathname === '/api/documents/reindex/current') {
      send(200, ok(null))
      return
    }
    send(404, { error: { code: 'NOT_FOUND', message: '未找到接口' } })
  })
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve))
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], {
    cwd: new URL('..', import.meta.url),
    env: { ...process.env, VITE_TEST_PORT: '0', VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}` },
    stdio: ['ignore', 'pipe', 'pipe']
  })
  let logs = ''
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() })
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() })
  let browser
  try {
    const started = Date.now()
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) {
      await new Promise((resolve) => setTimeout(resolve, 50))
    }
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0]
    assert.ok(address, `Vite 启动失败：${logs}`)
    browser = await chromium.launch({ executablePath: chrome, headless: true })
    const page = await browser.newPage({ viewport: { width: 1440, height: 800 } })
    await page.goto(`${address}documents`)
    const directory = page.getByRole('region', { name: '资料列表' })
    const editor = page.getByRole('region', { name: '资料正文' })
    await directory.getByRole('link', { name: '测试资料 5' }).waitFor()
    assert.deepEqual(listRequests[0], { page: '1', page_size: '5' }, '首屏必须请求服务端第一页的五份资料')
    assert.equal(await directory.locator('.doc-item').count(), 5, '第一页仅渲染五行')
    assert.equal(await directory.getByRole('link', { name: '测试资料 6' }).count(), 0)
    assert.match(await directory.locator('.doc-card-sub').innerText(), /共 6 份 · 第 1 \/ 2 页/)
    await editor.getByText('从目录选择文档，查看和编辑正文。').waitFor()
    assert.deepEqual(detailRequests, [], '未选中时不请求正文')

    const desktop = await page.evaluate(() => {
      const card = document.querySelector('.doc-dir-card')
      const body = card.querySelector('.doc-dir-body')
      const head = card.querySelector('.doc-card-head')
      const pager = card.querySelector('.doc-pager')
      const foot = card.querySelector('.doc-dir-foot')
      const editor = document.querySelector('.doc-editor-card')
      const before = [head, pager, foot].map((el) => ({ top: el.getBoundingClientRect().top, bottom: el.getBoundingClientRect().bottom }))
      const dimensions = { cardHeight: card.getBoundingClientRect().height, editorHeight: editor.getBoundingClientRect().height, bodyClientHeight: body.clientHeight, bodyScrollHeight: body.scrollHeight, maxHeight: parseFloat(getComputedStyle(card).maxHeight), overflowY: getComputedStyle(body).overflowY, before }
      body.scrollTop = body.scrollHeight
      return { ...dimensions, scrollTop: body.scrollTop, after: [head, pager, foot].map((el) => ({ top: el.getBoundingClientRect().top, bottom: el.getBoundingClientRect().bottom })), cardTop: card.getBoundingClientRect().top, cardBottom: card.getBoundingClientRect().bottom }
    })
    assert.ok(desktop.cardHeight <= desktop.maxHeight + 1, `目录不得超过最大高度：${JSON.stringify(desktop)}`)
    assert.ok(desktop.bodyScrollHeight > desktop.bodyClientHeight && desktop.scrollTop > 0, `五行应仅在列表内部滚动：${JSON.stringify(desktop)}`)
    assert.equal(desktop.overflowY, 'auto')
    assert.deepEqual(desktop.after, desktop.before, '滚动列表不应带动标题、分页或底部说明')
    assert.ok(desktop.before[0].top >= desktop.cardTop && desktop.before[2].bottom <= desktop.cardBottom + 1, '标题、分页与底部说明应在目录卡片内可见')
    assert.ok(desktop.before[0].bottom <= desktop.before[1].top && desktop.before[1].bottom <= desktop.before[2].top, '固定区应按标题、分页、底部排列')
    assert.ok(desktop.editorHeight + 40 < desktop.cardHeight, `无选中时编辑区不应被目录强拉到同高：${JSON.stringify(desktop)}`)

    await directory.getByRole('navigation', { name: '资料分页' }).getByRole('button', { name: '下一页' }).click()
    await directory.getByRole('link', { name: '测试资料 6' }).waitFor()
    assert.ok(listRequests.some((params) => params.page === '2' && params.page_size === '5'), `下一页应请求服务端：${JSON.stringify(listRequests)}`)
    assert.equal(await directory.locator('.doc-item').count(), 1, '第二页只显示第六份资料')
    assert.equal(await directory.getByRole('link', { name: '测试资料 5' }).count(), 0)
    await directory.getByRole('link', { name: '测试资料 6' }).click()
    await page.getByRole('textbox', { name: 'Markdown 正文', exact: true }).waitFor()
    assert.equal(await page.getByRole('textbox', { name: 'Markdown 正文', exact: true }).inputValue(), '# 第 6 份资料\n独立的阅读正文 6')
    assert.ok(detailRequests.includes(6), '阅读第六份必须读取独立详情接口')
    assert.match(page.url(), /\/documents\/6\?page=2$/)

    await page.setViewportSize({ width: 390, height: 844 })
    await directory.getByRole('navigation', { name: '资料分页' }).getByRole('button', { name: '上一页' }).click()
    await directory.getByRole('link', { name: '测试资料 5' }).waitFor()
    assert.equal(await directory.locator('.doc-item').count(), 5)
    const mobile = await page.evaluate(() => {
      const card = document.querySelector('.doc-dir-card')
      const body = card.querySelector('.doc-dir-body')
      return { maxHeight: getComputedStyle(card).maxHeight, overflowY: getComputedStyle(body).overflowY, cardHeight: card.getBoundingClientRect().height, bodyClientHeight: body.clientHeight, bodyScrollHeight: body.scrollHeight, pageScrollWidth: document.documentElement.scrollWidth, viewportWidth: document.documentElement.clientWidth }
    })
    assert.equal(mobile.maxHeight, 'none', '手机目录不应限制高度')
    assert.equal(mobile.overflowY, 'visible', '手机列表应随页面滚动而非嵌套滚动')
    assert.ok(mobile.bodyScrollHeight <= mobile.bodyClientHeight + 1, `手机列表不得产生内部滚动区域：${JSON.stringify(mobile)}`)
    assert.ok(mobile.pageScrollWidth <= mobile.viewportWidth, `手机页面不得横向溢出：${JSON.stringify(mobile)}`)
  } finally {
    await browser?.close()
    if (vite.exitCode === null && vite.signalCode === null) {
      const closed = new Promise((resolve) => vite.once('close', resolve))
      vite.kill()
      await closed
    }
    await new Promise((resolve) => backend.close(resolve))
  }
})
