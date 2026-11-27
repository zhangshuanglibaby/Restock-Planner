import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { createServer } from 'node:http'
import test from 'node:test'
import { chromium } from 'playwright-core'

const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const suite = existsSync(chrome) ? test : test.skip
const ok = (data) => ({ data, meta: { request_id: 'snapshot-browser-test' } })
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

suite('工作簿日期预填、手工覆盖与过期识别响应', { timeout: 60000 }, async () => {
  const inspectResponses = []
  const validationDates = []
  const backend = createServer(async (request, response) => {
    const url = new URL(request.url, 'http://127.0.0.1')
    const send = (data) => { response.writeHead(200, { 'Content-Type': 'application/json' }); response.end(JSON.stringify(ok(data))) }
    if (url.pathname === '/api/auth/me') { send({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf-snapshot' }); return }
    if (url.pathname === '/api/import-batches' && request.method === 'GET') { send({ items: [], current_batch_id: null }); return }
    if (url.pathname === '/api/import-batches/workbook/inspect') {
      let body = ''; for await (const chunk of request) body += chunk.toString()
      assert.equal(request.headers['x-csrf-token'], 'csrf-snapshot')
      const reply = inspectResponses.shift() ?? { as_of_date: null, issues: [] }
      await pause(reply.delay ?? 0)
      send({ as_of_date: reply.as_of_date, issues: [] })
      return
    }
    if (url.pathname === '/api/import-batches/workbook/validate') {
      let body = ''; for await (const chunk of request) body += chunk.toString()
      validationDates.push(body.match(/name="as_of_date"\r\n\r\n([^\r]*)/)?.[1])
      send({ valid: true, files: {}, issues: [] })
      return
    }
    response.writeHead(404); response.end()
  })
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve))
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], {
    cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}`, VITE_TEST_PORT: '0' }, stdio: ['ignore', 'pipe', 'pipe'],
  })
  let logs = ''
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() })
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() })
  let browser
  try {
    const started = Date.now()
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await pause(50)
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0]
    assert.ok(address, logs)
    browser = await chromium.launch({ executablePath: chrome, headless: true })
    const page = await browser.newPage()
    await page.goto(`${address}imports`)
    await page.getByRole('heading', { name: '导入补货数据' }).waitFor()
    const upload = (name) => page.getByLabel('选择 Excel 工作簿').setInputFiles({ name: `${name}.xlsx`, mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from(name) })
    const date = page.getByLabel('数据基准日')
    await page.getByLabel('批次名称').fill('盘点')
    inspectResponses.push({ as_of_date: '2026-11-19' })
    await upload('first')
    await page.waitForFunction(() => document.querySelector('#import-date')?.value === '2026-11-19')
    assert.equal(await date.inputValue(), '2026-11-19')
    assert.equal(await page.locator('.imports-date-hint').count(), 0)
    await page.getByRole('button', { name: '检查数据', exact: true }).click()
    await page.getByText('检查通过，可以点击「确认导入」', { exact: false }).waitFor()
    assert.equal(await page.locator('.imports-result').count(), 0) // 预检通过只显示状态提示，不再展示工作表摘要。
    assert.equal(await page.getByRole('button', { name: '确认导入' }).isEnabled(), true)
    assert.equal(validationDates.at(-1), '2026-11-19')
    await date.fill('2026-11-18')
    inspectResponses.push({ as_of_date: '2026-11-20', delay: 250 })
    await upload('second')
    await date.fill('2026-11-17')
    await page.getByText('工作簿库存快照日期为 2026-11-20', { exact: false }).waitFor()
    assert.equal(await date.inputValue(), '2026-11-17')
    inspectResponses.push({ as_of_date: '2026-11-21', delay: 400 }, { as_of_date: '2026-11-22' })
    await upload('third')
    await upload('fourth')
    await page.getByText('工作簿库存快照日期为 2026-11-22', { exact: false }).waitFor()
    await pause(500)
    assert.equal(await date.inputValue(), '2026-11-17')
    await page.getByRole('button', { name: '移除文件' }).click()
    assert.equal(await date.inputValue(), '2026-11-17')
  } finally {
    await browser?.close()
    if (vite.exitCode === null && vite.signalCode === null) { const closed = new Promise((resolve) => vite.once('close', resolve)); vite.kill(); await closed }
    await new Promise((resolve) => backend.close(resolve))
  }
})
