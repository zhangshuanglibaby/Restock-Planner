// 第一步：用真实 Chrome 和受控 HTTP 后端验证列表外部行为，不在测试中重算补货公式。
import assert from 'node:assert/strict' // 对可见文本、请求参数和跨批次隔离做断言。
import { spawn } from 'node:child_process' // 启动真实 Vue 应用开发服务器。
import { existsSync } from 'node:fs' // Chrome 不可用时明确跳过浏览器验收。
import { createServer } from 'node:http' // 模拟服务端公开的 JSON 契约。
import test from 'node:test' // 沿用仓库现有测试运行器。
import { chromium } from 'playwright-core' // 在浏览器中实际点击筛选与翻页。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 与已有测试使用相同浏览器。
const suite = existsSync(chrome) ? test : test.skip // 无浏览器不能冒充行为验证通过。
const ok = (data, meta = {}) => ({ data, meta: { request_id: 'risk-browser', ...meta } }) // 保持服务端 data/meta 封装。
const row = (code, extra = {}) => ({ sku_code: code, style_code: 'STYLE', style_name: '测试款', color: '黑', size: 'M', supplier_code: 'S', sale_status: 'normal', inventory_units: 8, total_sold_units: 28, valid_days: 14, average_daily_units_display: 2, average_daily_units_display_2dp: '2.00', coverage_days_display: '约 4 天', lead_time_days: 6, recommendation_units: 0, risk: '存在断货风险', review_status: '待处理', warnings: [{ code: 'LEAD_TIME_SHORTAGE', message: '2026-11-23 交期内余额 -4 件，可能在补货到达前缺货' }], ...extra }) // v4 列表响应由服务端给出，前端不计算交期需求。
const batches = [1, 2].map((id) => ({ id, name: `第${id}批`, as_of_date: id === 1 ? '2026-11-19' : '2026-10-19', rule_version: '5', safety_days: null, imported_at: '2026-11-20T00:00:00Z', sku_count: 30, record_counts: {}, is_current: id === 1 })) // 两个交期规则快照独立展示。
suite('风险工作台的筛选、返回、零建议和历史批次隔离', async () => { // 浏览器层观察服务端驱动的真实交互。
  let currentId = 1 // 当前指针由受控后端维护。
  let delayOld = false // 模拟切换时旧请求晚到。
  let failNext = false // 模拟一次列表网络故障。
  const requests = [] // 记录页面真正发出的筛选及分页参数。
  const backend = createServer(async (request, response) => { // 后端替身实现公开路由。
    const url = new URL(request.url, 'http://127.0.0.1') // 解析路径与查询字符串。
    const send = (status, payload) => { response.writeHead(status, { 'Content-Type': 'application/json' }); response.end(JSON.stringify(payload)) } // 返回真实 JSON 响应。
    if (url.pathname === '/api/auth/me') { send(200, ok({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf' })); return } // 使用已恢复的服务端会话。
    if (url.pathname === '/api/import-batches' && request.method === 'GET') { send(200, ok({ items: batches.map((batch) => ({ ...batch, is_current: batch.id === currentId })), current_batch_id: currentId }, { page: 1, page_size: 100, total: 2 })); return } // 历史快照包括不同基准日。
    if (url.pathname === '/api/import-batches/current' && request.method === 'PUT') { let body = ''; for await (const chunk of request) body += chunk; currentId = JSON.parse(body).batch_id; send(200, ok({ current_batch_id: currentId })); return } // 切换只在服务端确认后生效。
    const match = url.pathname.match(/^\/api\/batches\/(\d+)\/skus(?:\/(.+))?$/) // 列表和详情都显式绑定批次。
    if (match && request.method === 'GET') { // 根据 URL 返回同一批次的数据。
      const id = Number(match[1]) // 路径批次不能从当前指针隐式推断。
      if (match[2]) { const code = decodeURIComponent(match[2]); send(200, ok({ ...row(code), batch_id: id, sku_code: code, stock_days: Number(url.searchParams.get('stock_days') ?? 7), as_of_date: batches[id - 1].as_of_date, latest_review: null, review_history: [] })); return } // 详情替身包含真实后端的空复核历史。
      requests.push({ id, params: Object.fromEntries(url.searchParams) }) // 检查过滤和分页实际交给服务端。
      if (failNext) { failNext = false; send(503, { error: { code: 'UNAVAILABLE', message: '服务暂不可用' }, request_id: 'risk-browser' }); return } // 网络失败不能显示旧行。
      if (delayOld && id === 1) { delayOld = false; await new Promise((resolve) => setTimeout(resolve, 1200)) } // 故意让旧批次响应晚于新批次。
      const items = id === 2 ? [row('HISTORY', { coverage_days_display: '少于 1 天', average_daily_units_display: 3, average_daily_units_display_2dp: '2.36', recommendation_units: null, risk: '需人工核查' })] : url.searchParams.has('q') && url.searchParams.get('q') === 'none' ? [] : url.searchParams.get('page') === '2' ? [row('SECOND', { recommendation_units: 10 })] : [row('ZERO', { average_daily_units_display_2dp: undefined, average_daily_units_raw: '2' }), row('SHORT', { recommendation_units: 4, risk: '存在断货风险', warnings: [{ code: 'LEAD_TIME_SHORTAGE', message: '2026-11-23 交期内余额 -4 件，可能在补货到达前缺货' }] }), row('UNKNOWN', { average_daily_units_display: null, average_daily_units_display_2dp: null, coverage_days_display: null, recommendation_units: null, risk: '需人工核查', warnings: [{ code: 'MISSING_INVENTORY', message: '缺少该 SKU 的库存记录，请人工核查' }, { code: 'MISSING_LEAD_TIME', message: '供应商交期缺失或不合法，请人工核查' }] }), row('SEASON', { sale_status: 'season_end', coverage_days_display: null, risk: '需人工核查', recommendation_units: null, warnings: [{ code: 'SHORT_SALES_WINDOW', message: '销售窗口较短' }, { code: 'SPECIAL_SALE_STATUS', message: '经营状态为 season_end，请人工核查' }] }), row('WATCH', { coverage_days_display: null, risk: '均值参考性弱', recommendation_units: null, warnings: [{ code: 'ZERO_SALES', message: '有效日总销量为零，无法给出确定建议量' }] }), row('NO_REASON', { coverage_days_display: null, risk: '需人工核查', recommendation_units: null, warnings: [] })] // 服务端区分明确阻断原因、非阻断提示与未提供原因的兜底。
      send(200, ok({ batch_id: id, as_of_date: batches[id - 1].as_of_date, items }, { page: Number(url.searchParams.get('page')), page_size: 20, total: id === 2 ? 1 : url.searchParams.get('q') === 'none' ? 0 : 21 })); return // 分页总数刻意大于当前页行数。
    } // 结束 SKU 接口。
    send(404, { error: { code: 'NOT_FOUND', message: '未找到接口' } }) // 不为未知路由伪造成功。
  }) // 结束受控后端。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 动态本机端口避免与实际后端冲突。
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_TEST_PORT: '0', VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}` }, stdio: ['ignore', 'pipe', 'pipe'] }) // 从真实应用入口启动页面。
  let logs = '' // 保存启动日志供失败诊断。
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 读取动态开发服务地址。
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 保留启动错误。
  let browser // finally 确保关闭浏览器。
  try { // 从登录后默认工作台完成全部行为验收。
    const started = Date.now() // 对启动等待设置明确期限。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50)) // 等待页面真正可访问。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 捕获实际端口。
    assert.ok(address, `Vite 启动失败：${logs}`) // 无服务器即测试失败。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 使用真实无头 Chrome。
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } }) // 同时检查窄屏不会整页溢出。
    await page.goto(`${address}workspace`) // 浏览器主动进入默认工作台。
    await page.getByText('ZERO', { exact: false }).first().waitFor() // 默认按后端给出的顺序呈现。
    for (const [title, fragment] of [
      ['覆盖天数', '不把尚未到货的货算进当前库存'],
      ['交期', '与到货后的备货天数共同决定补货目标水位'],
      ['建议补货量', '有效日均销量 ×（供应商交期＋备货天数）'],
      ['复核状态', '复核不等于采购下单'],
    ]) { // 表头帮助必须可点击，并用业务语言说明口径和复核责任。
      await page.getByRole('button', { name: `了解${title}` }).click()
      const popup = page.locator('.workspace-help-popover').filter({ visible: true }).first()
      await popup.getByText(fragment, { exact: false }).waitFor()
      assert.equal(await popup.evaluate((element) => getComputedStyle(element).backgroundColor), 'rgb(255, 255, 255)') // 说明不穿透下层表格。
    }
    assert.equal(await page.getByRole('columnheader', { name: '风险状态', exact: true }).count(), 1) // 风险状态作为尺码前的独立列。
    assert.deepEqual(await page.locator('.workspace-home .workspace-table thead th').allTextContents().then((labels) => labels.map((label) => label.trim())), ['款式 / 颜色 / SKU', '风险状态', '尺码', '可售件数', '销量', '覆盖天数', '交期', '建议补货量', '复核状态', '操作']) // v4 仅保留交期与建议量，表头均保持单行。
    assert.equal(await page.locator('.workspace-home .workspace-table thead th').count(), 10) // 表头和数据列均保持对齐。
    const headers = await page.locator('.workspace-table thead th').evaluateAll((items) => items.map((th) => ({ whiteSpace: getComputedStyle(th).whiteSpace, fontSize: getComputedStyle(th).fontSize, height: th.getBoundingClientRect().height })))
    assert.ok(headers.every((header) => header.whiteSpace === 'nowrap' && header.fontSize === '12px'), '全部表头保持单行 12px')
    const rowStyles = await page.getByRole('row', { name: /ZERO/ }).evaluate((row) => {
      const cell = row.querySelector('th.sku-col-item')
      return { paddingTop: getComputedStyle(cell).paddingTop, paddingBottom: getComputedStyle(cell).paddingBottom, fontSizes: [...row.querySelectorAll('.sku-name, .sku-num, .sku-empty, .sku-coverage, .sku-review-status, a.sku-detail-link')].map((element) => getComputedStyle(element).fontSize) }
    })
    assert.equal(rowStyles.paddingTop, '10px')
    assert.equal(rowStyles.paddingBottom, '10px')
    assert.ok(rowStyles.fontSizes.every((size) => size === '12px'), '列表文案均使用 12px')
    for (const width of [390, 1280]) { // 手机和桌面横向滚动时末三列始终钉在右侧。

      await page.setViewportSize({ width, height: 844 })
      const layout = await page.locator('.workspace-table-wrap').evaluate((wrap) => {
        const table = wrap.querySelector('table')
        const selectors = ['sku-col-reference', 'sku-col-review', 'sku-col-action']
        const positions = () => selectors.map((name) => {
          const header = table.querySelector(`thead .${name}`)
          const cell = table.querySelector(`tbody .${name}`)
          return { header: header.getBoundingClientRect().left, cell: cell.getBoundingClientRect().left, right: header.getBoundingClientRect().right, headerColor: getComputedStyle(header).backgroundColor, cellColor: getComputedStyle(cell).backgroundColor, headerBorder: getComputedStyle(header).borderBottomWidth, cellBorder: getComputedStyle(cell).borderBottomWidth }
        })
        const before = positions()
        const maxScroll = wrap.scrollWidth - wrap.clientWidth
        wrap.scrollLeft = maxScroll
        const after = positions()
        return { before, after, maxScroll, right: wrap.getBoundingClientRect().right }
      })
      assert.ok(layout.maxScroll > 0, `${width}px 下表格应能横向滚动`)
      for (let index = 0; index < 3; index++) { // 表头和内容单元格都不能随滚动条移动。
        assert.ok(Math.abs(layout.before[index].header - layout.after[index].header) < 1)
        assert.ok(Math.abs(layout.before[index].cell - layout.after[index].cell) < 1)
        assert.ok(layout.before[index].header < layout.right)
        if (index < 2) assert.ok(layout.before[index].right <= layout.before[index + 1].header + 1, `${width}px 下固定列不应重叠`)
      }
      assert.equal(layout.before[0].headerColor, 'rgb(207, 254, 234)')
      assert.equal(layout.before[0].cellColor, 'rgb(207, 254, 234)')
      assert.equal(layout.before[0].headerBorder, '0px')
      assert.equal(layout.before[0].cellBorder, '0px')
      assert.ok(layout.before[0].right - layout.before[0].header <= (width === 390 ? 113 : 125), '建议补货量列不应被异常描述撑宽')
      await page.locator('.workspace-table-wrap').evaluate((wrap) => { wrap.scrollLeft = 0 })
    }
    await page.setViewportSize({ width: 390, height: 844 })
    for (const [code, risk] of [['ZERO', '存在断货风险'], ['SEASON', '需人工核查'], ['WATCH', '均值参考性弱']]) {
      const item = page.getByRole('row', { name: new RegExp(code) })
      assert.equal(await item.locator('td.sku-col-risk .sku-risk-badge').innerText(), risk)
      assert.equal(await item.locator('th, td').count(), 10)
    }
    assert.equal(await page.getByRole('row', { name: /SEASON/ }).locator('th.sku-col-item').innerText().then((text) => text.includes('season_end')), false) // 状态代码不进入首列。
    assert.equal(requests.at(-1).params.sort, 'risk') // 默认风险顺序由服务端执行。
    const leadCells = await page.getByRole('row', { name: /ZERO/ }).locator('td').allTextContents()
    assert.deepEqual(leadCells.slice(5, 8).map((value) => value.trim().replace(/\s+/g, ' ')), ['6 天', '0 件', '待处理']) // 交期与建议量直接来自服务端。
    for (const code of ['UNKNOWN', 'SEASON', 'WATCH', 'NO_REASON']) assert.equal(await page.getByRole('row', { name: new RegExp(code) }).locator('td.sku-col-reference').innerText(), '人工介入') // 异常原因留在详情，不撑宽建议列。
    await page.getByRole('row', { name: /ZERO/ }).getByText('0', { exact: true }).waitFor() // 确定建议零件不显示占位符。
    await page.getByRole('row', { name: /UNKNOWN/ }).locator('.sku-coverage-reasons').getByText('缺少该 SKU 的库存记录，请人工核查').waitFor() // 多项阻断原因均在覆盖列可见。
    await page.getByRole('row', { name: /UNKNOWN/ }).locator('.sku-coverage-reasons').getByText('供应商交期缺失或不合法，请人工核查').waitFor()
    assert.deepEqual(await page.getByRole('row', { name: /SEASON/ }).locator('.sku-coverage-reasons span').allTextContents(), ['经营状态为季末，请人工核查']) // 不输出原始状态代码，短窗口提示也不是覆盖缺失原因。
    await page.getByRole('row', { name: /WATCH/ }).locator('.sku-coverage-reasons').getByText('有效日总销量为零，无法给出确定建议量').waitFor()
    await page.getByRole('row', { name: /NO_REASON/ }).locator('.sku-coverage-reasons').getByText('暂无法估算，请查看详情').waitFor() // 后端未给原因时不空白。
    assert.equal(await page.getByRole('row', { name: /ZERO/ }).locator('.sku-coverage').innerText(), '约 4 天') // 可计算时仍展示原覆盖天数。
    const salesCell = page.getByRole('row', { name: /ZERO/ }).locator('td.sku-sales') // 销量依据和取整后的日均分两行展示。
    assert.equal(await page.getByRole('columnheader', { name: /销量/ }).count(), 1) // 列标题保持简洁。
    assert.equal(await salesCell.locator('.sku-sales-total').innerText(), '共售 28 件 / 14 有效日') // 原始销量及日数先展示。
    await salesCell.getByText('约 2.00 件/天').waitFor() // 列表直接读取后端两位小数字符串。
    assert.equal(await page.getByRole('row', { name: /UNKNOWN/ }).locator('td.sku-sales .sku-empty').innerText(), '—') // 无有效日时不自行推算。
    assert.equal(await salesCell.evaluate((cell) => { const total = cell.querySelector('.sku-sales-total').getBoundingClientRect(); const rate = cell.querySelector('.sku-rate').getBoundingClientRect(); return rate.top >= total.bottom }), true) // 两行不再横向挤在一起。
    assert.equal(await salesCell.innerText().then((text) => text.includes('窗口')), false) // 列表不重复显示窗口天数。
    await page.getByRole('row', { name: /ZERO/ }).getByRole('link', { name: '查看风险提示' }).click() // 存在断货风险且建议零件仍可查看警告。
    await page.getByText('交期内余额 -4 件，可能在补货到达前缺货').first().waitFor() // 提示来自真实详情接口响应。
    await page.getByRole('link', { name: '返回风险列表' }).click() // 返回此前列表地址。
    await page.getByLabel('风险状态', { exact: true }).selectOption('存在断货风险') // 风险筛选同时保存在 URL。
    await page.getByLabel('复核状态', { exact: true }).selectOption('待处理') // 复核筛选独立传给服务端。
    await page.getByLabel('排序').selectOption('coverage_days') // 排序使用接口允许的白名单。
    await page.getByLabel('供应商代码').fill('S') // 填入精确供应商代码。
    await page.getByLabel('供应商代码').press('Tab') // 失焦时提交筛选。
    await page.waitForURL(/supplier=S/) // 待供应商筛选完成再输入搜索草稿，避免重建表单清空输入。
    await page.getByLabel('SKU / 款式关键词').fill('STYLE') // 搜索值不即时触发请求。
    await page.getByRole('button', { name: '搜索', exact: true }).click() // 显式提交关键词。
    await page.waitForURL(/q=STYLE/) // 地址栏提交完成后再检查相应请求。
    await page.waitForFunction(() => document.querySelector('input[name="keyword"]')?.value === 'STYLE') // 新查询渲染结束后核对页面。
    assert.deepEqual(requests.at(-1).params, { page: '1', page_size: '20', sort: 'coverage_days', q: 'STYLE', supplier: 'S', risk: '存在断货风险', review: '待处理' }) // 四种条件及排序全部在后端执行。
    await page.getByRole('button', { name: '下一页' }).click() // 分页使用 meta.total。
    await page.getByText('SECOND', { exact: false }).first().waitFor() // 第二页来自服务端而非本地截取。
    assert.match(page.url(), /page=2/) // 当前页写在 URL 里。
    await page.getByRole('row', { name: /SECOND/ }).getByRole('link', { name: '查看详情' }).click() // 从筛选后的第二页进入详情。
    await page.getByRole('link', { name: '返回风险列表' }).click() // 返回时恢复筛选和页码。
    await page.getByText('SECOND', { exact: false }).first().waitFor() // 返回后第二页仍来自后端。
    await page.waitForFunction(() => document.querySelector('[aria-label="SKU 分页"]')?.textContent?.includes('第 2 / 2 页')) // 等待异步恢复请求完成。
    assert.equal(requests.at(-1).params.page, '2') // 恢复仍发出服务端第二页请求。
    await page.getByLabel('SKU / 款式关键词').fill('none') // 构造服务端无匹配结果。
    await page.getByRole('button', { name: '搜索', exact: true }).click() // 空结果仍保留可清除的条件。
    await page.getByText('没有匹配的 SKU', { exact: false }).waitFor() // 空筛选具有明确提示。
    await page.getByRole('button', { name: '清除条件' }).first().click() // 用户可回到默认风险列表。
    await page.getByText('ZERO', { exact: false }).first().waitFor() // 重置后重新查询。
    failNext = true // 下次请求返回服务器错误。
    await page.getByRole('button', { name: '下一页' }).click() // 错误发生于一次新页请求。
    await page.getByText('服务暂不可用').waitFor() // 失败信息和重试按钮可见。
    assert.equal(await page.getByText('ZERO', { exact: false }).count(), 0) // 错误页不残留先前数据。
    await page.getByRole('button', { name: '重试' }).click() // 用户能执行恢复动作。
    await page.getByText('SECOND', { exact: false }).first().waitFor() // 成功重试展示新页。
    delayOld = true // 触发旧批次的延迟请求。
    await page.getByRole('button', { name: '上一页' }).click() // 旧批次请求在网络中悬挂。
    await page.getByLabel('切换批次').selectOption('2') // 立刻切换服务端当前指针。
    await page.getByText('HISTORY', { exact: false }).first().waitFor() // 新批次基准日和 SKU 被展示。
    assert.equal(await page.getByRole('row', { name: /HISTORY/ }).locator('.sku-rate').innerText(), '约 2.36 件/天') // 即使旧整数字段为 3，也必须使用后端两位小数字段。
    assert.ok(await page.getByText('2026-10-19', { exact: false }).count()) // 历史基准日由所选批次决定。
    await page.getByText('少于 1 天').waitFor() // 不足一天只展示后端文本。
    await new Promise((resolve) => setTimeout(resolve, 1400)) // 等待旧请求迟到以验证代际保护。
    assert.equal(await page.getByText('ZERO', { exact: false }).count(), 0) // 旧批次行绝不混入新列表。
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) // 手机宽度下页面无整体横向滚动。
  } finally { // 成败均释放进程和监听。
    await browser?.close() // 关闭 Chrome。
    vite.kill() // 停止开发服务器。
    await new Promise((resolve) => backend.close(resolve)) // 关闭后端替身。
  } // 结束资源清理。
}) // 结束风险工作台浏览器验收。
