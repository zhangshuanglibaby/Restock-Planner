// 第一步：用真实 Chrome 和受控 HTTP 服务验收独立复核历史页，而不是在测试里伪造页面行为。
import assert from 'node:assert/strict' // 核对真实 URL、列表数据、错误状态和下载文件。
import { spawn } from 'node:child_process' // 启动真实 Vite 应用入口。
import { existsSync } from 'node:fs' // 没有本机 Chrome 时明确跳过浏览器验收。
import { readFile } from 'node:fs/promises' // 读取浏览器实际保存的 CSV 文件。
import { createServer } from 'node:http' // 只模拟服务端公开的复核接口。
import test from 'node:test' // 沿用仓库已有测试执行器。
import { chromium } from 'playwright-core' // 在真实 Chrome 中操作筛选、翻页和下载。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 沿用项目既有 Chrome 路径。
const suite = existsSync(chrome) ? test : test.skip // 未安装 Chrome 不得声称浏览器行为通过。
const ok = (data, meta = {}) => ({ data, meta: { request_id: 'reviews-browser', ...meta } }) // 复用后端 data/meta 分页封装。
const record = (id, batch, sku, action, original, final, date, reason = null) => ({ id, batch_id: batch, sku_code: sku, action, original_units: original, final_units: final, reason, operator_id: 7, created_at: `${date}T10:00:00Z`, rule_snapshot: {} }) // 每个数量都来自受控服务响应。
const current = [record(30, 2, 'ZERO-B', 'confirm', 0, 0, '2026-11-19'), record(29, 2, 'NULL-B', 'needs_data', null, null, '2026-11-18', '补齐库存'), ...Array.from({ length: 18 }, (_, index) => record(28 - index, 2, `FILL-${index}`, 'confirm', 5, 5, '2026-11-17')), record(1, 2, 'LAST-B', 'adjust', 8, 3, '2026-11-16', '人工改量')] // 二十一条当前批次记录由服务端分页。
const historical = [record(50, 1, 'OLD-SKU', 'adjust', 10, 0, '2026-10-19', '旧批次调整为零'), record(49, 1, 'OLD-NOTE', 'needs_data', null, null, '2026-10-18', '缺失库存记录')] // 历史批次同时覆盖零和缺值。
suite('复核历史：当前批次、跨批次、筛选分页、导出和失败恢复', { timeout: 90000 }, async () => { // 第二步：使用单个隔离的真实浏览器会话。
  const lists = [] // 逐次观察列表请求是否真正交给后端。
  const exports = [] // 单独观察导出是否遗漏分页参数。
  let failList = false // 注入一次可重试的查询故障。
  let failExport = false // 注入一次可重试的导出故障。
  let emptyExport = false // 注入一次 HTTP 成功但文件为空的故障。
  let noRecords = false // 区分全局暂无记录和筛选无结果。
  const backend = createServer((request, response) => { // 测试替身不做前端筛选或补货计算。
    const url = new URL(request.url, 'http://127.0.0.1') // 分开读取路径与实际查询参数。
    const send = (status, payload) => { response.writeHead(status, { 'Content-Type': 'application/json' }); response.end(JSON.stringify(payload)) } // 统一发送后端 JSON 封装。
    if (request.method === 'GET' && url.pathname === '/api/auth/me') { send(200, ok({ id: 7, username: 'operator', role: 'admin', csrf_token: 'csrf' })); return } // 浏览器已登录的会话恢复。
    if (request.method === 'GET' && url.pathname === '/api/import-batches') { send(200, ok({ items: [{ id: 2, name: '当前批次', as_of_date: '2026-11-19', is_current: true }, { id: 1, name: '旧批次', as_of_date: '2026-10-19', is_current: false }], current_batch_id: 2 }, { page: 1, page_size: 100, total: 2 })); return } // 当前指针始终为二，旧记录必须保留自己的一。
    if (request.method === 'GET' && (url.pathname === '/api/reviews' || url.pathname === '/api/reviews/export')) { // 查询和导出共享后端筛选语义。
      const params = Object.fromEntries(url.searchParams) // 保留每个请求的真实 URL 参数。
      const isExport = url.pathname.endsWith('/export') // 导出不应该带分页。
      ;(isExport ? exports : lists).push(params) // 记录实际发出的两类网络请求。
      if (!isExport && failList) { failList = false; send(503, { error: { code: 'UNAVAILABLE', message: '复核列表暂不可用' }, request_id: 'reviews-browser' }); return } // 故障不返回旧数据。
      if (isExport && failExport) { failExport = false; send(503, { error: { code: 'UNAVAILABLE', message: '复核导出暂不可用' }, request_id: 'reviews-browser' }); return } // 错误 JSON 绝不能当 CSV 下载。
      if (isExport && emptyExport) { emptyExport = false; response.writeHead(200, { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="review-results.csv"' }); response.end(); return } // 空 blob 即使状态码为二百也不能下载。
      const rows = noRecords ? [] : [...current, ...historical].filter((item) => (!params.batch_id || item.batch_id === Number(params.batch_id)) && (!params.sku_code || item.sku_code === params.sku_code) && (!params.action || item.action === params.action) && (!params.start_at || item.created_at >= params.start_at) && (!params.end_at || item.created_at <= params.end_at)) // 用服务端条件决定结果而非客户端切片全量历史。
      if (isExport) { const csv = '﻿批次ID,SKU,动作,原建议量,最终量,原因/备注,操作者ID,复核时间\r\n' + rows.map((item) => `${item.batch_id},${item.sku_code},${item.action},${item.original_units ?? ''},${item.final_units ?? ''},${item.reason ?? ''},${item.operator_id},${item.created_at}\r\n`).join(''); response.writeHead(200, { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="review-results.csv"' }); response.end(csv); return } // 文件含真实响应体、BOM 与服务端附件名。
      const page = Number(params.page || 1) // 列表分页必须由后端执行。
      const size = Number(params.page_size || 20) // 页大小取真实请求的服务端参数。
      send(200, ok({ items: rows.slice((page - 1) * size, page * size) }, { page, page_size: size, total: rows.length })); return // total 为筛选后的真实总数。
    } // 结束复核查询与导出路由。
    send(404, { error: { code: 'NOT_FOUND', message: '未找到接口' } }) // 不为错误路径伪造成功。
  }) // 结束受控 HTTP 服务。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 隔离服务使用系统分配的端口。
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_TEST_PORT: '0', VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}` }, stdio: ['ignore', 'pipe', 'pipe'] }) // 真正加载项目应用，不模拟 Vue 组件。
  let logs = '' // 收集启动地址与潜在异常。
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // Vite 会打印随机端口。
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 启动异常进入测试诊断。
  let browser // finally 负责释放 Chrome。
  try { // 第三步：逐项通过可访问控件验收用户行为。
    const started = Date.now() // 限制开发服务启动等待。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50)) // 等待 Vite 实际监听。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 取得本次随机浏览器入口。
    assert.ok(address, `Vite 启动失败：${logs}`) // 服务器启动失败不能算通过。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 所有操作都发生在真实 Chrome。
    const page = await browser.newPage({ acceptDownloads: true, viewport: { width: 390, height: 844 } }) // 允许浏览器保存真实文件，并覆盖窄屏。
    let downloads = 0 // 错误响应期间不能触发下载事件。
    page.on('download', () => { downloads += 1 }) // 统计 Chrome 而非 fetch 假下载。
    await page.goto(`${address}reviews`) // 从固定地址直接进入复核历史。
    await page.getByRole('row', { name: /ZERO-B/ }).waitFor() // 默认应加载当前批次二的记录。
    assert.equal(lists.at(-1).batch_id, '2') // 默认当前批次必须显式发送到服务端。
    assert.equal(await page.getByText('OLD-SKU').count(), 0) // 默认列表不能混入旧批次。
    await page.getByRole('row', { name: /ZERO-B/ }).getByText('0', { exact: true }).first().waitFor() // 服务端确定的零必须如实显示。
    await page.getByRole('row', { name: /NULL-B/ }).getByText('—', { exact: true }).first().waitFor() // null 原建议不可被写成零。
    await page.getByRole('button', { name: '下一页' }).click() // 由服务端 total 决定是否有第二页。
    await page.getByRole('row', { name: /LAST-B/ }).waitFor() // 页二记录不是浏览器本地切片所得。
    assert.equal(lists.at(-1).page, '2') // 翻页确实发出后端第二页请求。
    await page.getByRole('button', { name: '上一页' }).click() // 可回到第一批记录的第一页。
    await page.getByRole('row', { name: /ZERO-B/ }).waitFor() // 上一页重新得到后端结果。
    assert.equal(lists.at(-1).page, '1') // 翻回首页同样由后端处理。
    await page.getByLabel('批次', { exact: true }).selectOption('1') // 即使当前指针仍为二，也可选历史批次。
    await page.getByRole('row', { name: /OLD-SKU/ }).waitFor() // 旧批次记录来自批次一的服务端查询。
    assert.equal(lists.at(-1).batch_id, '1') // 选批次不是切换全局当前指针。
    await page.getByRole('row', { name: /OLD-SKU/ }).getByText('0', { exact: true }).first().waitFor() // 历史调整的最终零不能显示为缺失。
    await page.getByRole('row', { name: /OLD-NOTE/ }).getByText('—', { exact: true }).first().waitFor() // 历史 null 原建议不能显示为零。
    const oldLink = page.getByRole('row', { name: /OLD-SKU/ }).getByRole('link', { name: '查看详情' }) // 导航目标必须来自记录自身。
    assert.equal(new URL(await oldLink.getAttribute('href'), address).pathname, '/batches/1/skus/OLD-SKU') // 当前指针二不得代替历史记录的批次一。
    await oldLink.click() // 实际点击旧记录链接，而非只检查属性。
    await page.waitForURL(/\/batches\/1\/skus\/OLD-SKU/) // 地址栏保留历史批次和 SKU。
    await page.goto(`${address}reviews`) // 返回页面，继续测试服务端筛选。
    await page.getByRole('row', { name: /ZERO-B/ }).waitFor() // 等待当前批次默认状态恢复。
    await page.getByLabel('批次', { exact: true }).selectOption('1') // 重新指定旧批次作为组合条件。
    await page.waitForURL(/batch=1/) // 等待批次更改写入 URL 并重新渲染表单。
    await page.getByLabel('处理结果').selectOption('adjust') // 动作筛选会立即改变地址栏。
    await page.waitForURL(/action=adjust/) // 等待动作更改完成，避免清空尚未提交的草稿。
    await page.getByRole('row', { name: /OLD-SKU/ }).waitFor() // 动作查询完成后再填写文本草稿。
    await page.getByLabel('SKU', { exact: true }).fill('OLD-SKU') // SKU 应作为精确条件提交。
    await page.getByLabel('开始日期').fill('2026-10-01') // 起始时间约束旧记录。
    await page.getByLabel('结束日期').fill('2026-10-31') // 结束时间保留完整当日。
    const searched = page.waitForResponse((response) => response.url().includes('/api/reviews?') && new URL(response.url()).searchParams.get('sku_code') === 'OLD-SKU') // 等待带完整草稿条件的实际列表响应。
    await page.getByRole('button', { name: '搜索', exact: true }).click() // 显式提交全部过滤条件。
    await searched // 确保断言针对组合查询，而非之前的动作筛选响应。
    await page.waitForURL((url) => url.searchParams.get('sku') === 'OLD-SKU' && url.searchParams.get('start') === '2026-10-01' && url.searchParams.get('end') === '2026-10-31') // 地址栏先完整保存三个搜索条件。
    await page.getByRole('row', { name: /OLD-SKU/ }).waitFor() // 筛选结果由后端返回。
    assert.equal(await page.getByRole('row', { name: /OLD-NOTE/ }).count(), 0) // 处理结果过滤不能残留备注记录。
    const filtered = lists.at(-1) // 记录最后一次成功筛选的网络条件。
    assert.equal(filtered.batch_id, '1') // 确认历史批次筛选参数。
    assert.equal(filtered.sku_code, 'OLD-SKU') // 确认精确 SKU 参数。
    assert.equal(filtered.action, 'adjust') // 确认动作参数。
    const expectedStart = await page.evaluate(() => new Date('2026-10-01T00:00:00').toISOString()) // 服务端时间筛选必须包含浏览器本地首日零点。
    const expectedEnd = await page.evaluate(() => new Date('2026-10-31T23:59:59.999').toISOString()) // 结束时间必须包含本地末日最后一毫秒。
    assert.equal(filtered.start_at, expectedStart) // 起始日使用带时区的合法 ISO 时间。
    assert.equal(filtered.end_at, expectedEnd) // 结束日完整覆盖用户所选日期。
    assert.equal(filtered.page, '1') // 新条件从服务端第一页开始。
    failExport = true // 首次导出故意返回业务错误。
    await page.getByRole('button', { name: '导出复核结果' }).click() // 点击真实导出入口。
    await page.getByText('复核导出暂不可用').waitFor() // 错误原因应显示给用户。
    assert.equal(downloads, 0) // JSON 错误响应不得被保存为 CSV。
    emptyExport = true // 第二次返回空文件以验证响应体校验。
    await page.getByRole('button', { name: '导出复核结果' }).click() // 用户修复网络后再次导出。
    await page.getByText('导出文件为空', { exact: false }).waitFor() // 空文件也应给出可重试说明。
    assert.equal(downloads, 0) // HTTP 成功但零字节仍不能下载。
    const downloading = page.waitForEvent('download') // 仅在成功重试时监听实际 Chrome 下载。
    await page.getByRole('button', { name: '导出复核结果' }).click() // 第三次取得服务端真实 CSV。
    const download = await downloading // 等待浏览器保存附件。
    assert.equal(download.suggestedFilename(), 'review-results.csv') // 使用服务端 Content-Disposition 文件名。
    const csv = await readFile(await download.path(), 'utf8') // 检查实际保存的响应体而不是自行生成的预期文件。
    assert.ok(csv.startsWith('﻿批次ID,SKU,动作')) // UTF-8 BOM 与服务端表头均存在。
    assert.match(csv, /1,OLD-SKU,adjust,10,0,旧批次调整为零/) // 筛选后的历史记录及零最终量被导出。
    assert.doesNotMatch(csv, /ZERO-B|OLD-NOTE|LAST-B/) // 导出不混入当前批次或其他动作。
    assert.equal(exports.length, 3) // 每次失败或成功操作各触发一次请求。
    for (const params of exports) { for (const key of ['batch_id', 'sku_code', 'start_at', 'end_at', 'action']) assert.equal(params[key], filtered[key], `${key} 应与列表相同`); assert.equal(params.page, undefined); assert.equal(params.page_size, undefined) } // 导出共享筛选条件但绝不继承分页。
    await page.getByLabel('SKU', { exact: true }).fill('NO-MATCH') // 制造筛选无结果。
    await page.getByRole('button', { name: '搜索', exact: true }).click() // 服务端返回 total 为零。
    await page.getByText('没有符合条件的复核记录', { exact: false }).waitFor() // 筛选无结果须与故障区分。
    await page.getByRole('button', { name: '清除条件' }).first().click() // 用户可从无匹配状态恢复，页面两处入口选择筛选栏。
    await page.getByRole('row', { name: /ZERO-B/ }).waitFor() // 重置回当前批次，而非历史批次残留。
    failList = true // 下一次分页查询返回网络故障。
    await page.getByRole('button', { name: '下一页' }).click() // 在用户动作引起的查询上注入错误。
    await page.getByText('复核列表暂不可用').waitFor() // 失败显示真实服务端原因。
    assert.equal(await page.getByRole('row', { name: /ZERO-B/ }).count(), 0) // 失败页不展示过期的第一页数据。
    await page.getByRole('button', { name: '重试' }).click() // 通过页面重试而非刷新浏览器。
    await page.getByRole('row', { name: /LAST-B/ }).waitFor() // 恢复后保持第二页查询。
    assert.equal(lists.at(-1).page, '2') // 重试没有丢掉失败时的页码。
    noRecords = true // 模拟服务端从未产生任何复核记录。
    await page.goto(`${address}reviews`) // 用默认无筛选页面观察全局空状态。
    await page.getByText('暂无复核记录', { exact: false }).waitFor() // 全局暂无记录与筛选空结果文字不同。
    noRecords = false // 服务端数据恢复后页面应可再次读取。
    await page.reload() // 通过用户可执行的重新载入恢复页面。
    await page.getByRole('row', { name: /ZERO-B/ }).waitFor() // 空状态恢复为当前批次记录。
    assert.equal(await page.getByText('已通知采购系统').count(), 0) // 不宣称范围外采购通知。
    assert.equal(await page.getByText('采购单号').count(), 0) // 不凭空产生采购记录。
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) // 手机宽度不能产生整体横向溢出。
  } finally { // 第四步：无论断言结果均清理浏览器和临时服务。
    await browser?.close() // 释放真实 Chrome 和下载页面。
    if (vite.exitCode === null && vite.signalCode === null) { const closed = new Promise((resolve) => vite.once('close', resolve)); vite.kill(); await closed } // 停止并等待 Vite 退出。
    await new Promise((resolve) => backend.close(resolve)) // 关闭隔离后端监听端口。
  } // 结束资源清理。
}) // 结束 feature 06 浏览器行为验收。
