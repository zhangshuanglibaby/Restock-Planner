// 第一步：通过真实浏览器与受控接口响应验收决策详情，不在测试中实现后端补货公式。
import assert from 'node:assert/strict' // 断言页面可见内容和真实 HTTP 请求。
import { spawn } from 'node:child_process' // 从现有应用入口运行开发服务器。
import { existsSync } from 'node:fs' // 没有本地 Chrome 时明确跳过而非假装通过。
import { createServer } from 'node:http' // 替身只提供公开接口契约。
import test from 'node:test' // 保持项目现有测试运行方式。
import { chromium } from 'playwright-core' // 实际刷新、导航与手机视口。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 沿用仓库已有浏览器路径。
const suite = existsSync(chrome) ? test : test.skip // 缺少浏览器则不能验收外部行为。
const ok = (data) => ({ data, meta: { request_id: 'decision-browser' } }) // 与后端 JSON 包装一致。
const warning = (code, message) => ({ code, message }) // 测试服务端预先给出的业务提示。
const base = (code, changes = {}) => ({ batch_id: 1, sku_code: code, as_of_date: '2026-11-19', rule_version: '5', style_code: 'ST', style_name: '测试外套', color: '黑', size: 'M', sale_status: 'normal', supplier_code: 'S', supplier_name: '测试供应商', risk: '存在断货风险', inventory_units: 8, coverage_days_display: '约 4 天', coverage_days_raw: '4', sales_start_date: '2026-11-06', sales_end_date: '2026-11-19', recorded_days: 14, missing_days: 0, stockout_days: 0, valid_days: 14, total_sold_units: 28, sales_items: [{ sale_date: '2026-11-19', sold_units: 2, stockout: false, included: true }], average_daily_units_raw: '2', average_daily_units_display: 2, lead_time_days: 6, stock_days: 7, safety_days: null, target_days: 13, target_end_date: '2026-12-02', target_units_raw: '26', calculation: 'max(0, ceil(26 - 8))', recommendation_units: 18, warnings: [], latest_review: null, review_history: [], ...changes }) // 每个情境仅调整响应，不计算期望建议。
const examples = { // 明确区分缺数据、零销量、零库存和交期缺口。
  GAP: base('GAP', { recommendation_units: 0, inventory_units: 26, coverage_days_display: '约 13 天', calculation: 'max(0, ceil(26 - 26))', sales_items: Array.from({ length: 14 }, (_, index) => ({ sale_date: `2026-11-${String(index + 6).padStart(2, '0')}`, sold_units: 2, stockout: false, included: true })), warnings: [warning('LEAD_TIME_SHORTAGE', '2026-11-23 交期内余额 -2 件，可能在补货到达前缺货')] }), // 零建议与风险提示可并存，不使用在途抵扣。
  SIX: base('SIX', { valid_days: 6, recorded_days: 6, missing_days: 8, total_sold_units: 12, average_daily_units_raw: '2', coverage_days_display: null, target_units_raw: null, calculation: null, recommendation_units: null, risk: '需人工核查', warnings: [warning('INSUFFICIENT_VALID_DAYS', '有效销售日仅 6 天，不足 7 天，请人工核查')] }), // 不足七个有效日不可自动建议。
  MISSING: base('MISSING', { inventory_units: null, coverage_days_display: null, calculation: null, target_units_raw: null, recommendation_units: null, risk: '需人工核查', warnings: [warning('MISSING_INVENTORY', '缺少该 SKU 的库存记录，请人工核查')] }), // 库存缺行不可补零。
  ZERO: base('ZERO', { total_sold_units: 0, average_daily_units_raw: '0', average_daily_units_display: 0, coverage_days_display: null, target_units_raw: null, calculation: null, recommendation_units: null, risk: '均值参考性弱', warnings: [warning('ZERO_SALES', '有效日总销量为零，无法给出确定建议量')] }), // 零销量不可显示无限覆盖。
  SEASON: base('SEASON', { sale_status: 'season_end', coverage_days_display: null, calculation: null, target_units_raw: null, recommendation_units: null, risk: '需人工核查', warnings: [warning('SPECIAL_SALE_STATUS', '经营状态为 season_end，请人工核查')] }), // 季末属于特殊经营状态。
  EMPTY: base('EMPTY', { inventory_units: 0, coverage_days_display: '少于 1 天', coverage_days_raw: '0', calculation: 'max(0, ceil(26 - 0))', recommendation_units: 26 }), // 有效零库存仍有确定建议。
  FRACTION: base('FRACTION', { valid_days: 7, total_sold_units: 15, average_daily_units_raw: '15/7', average_daily_units_display: 3, average_daily_units_display_2dp: '2.14', coverage_days_display: '约 3 天', coverage_days_raw: '56/15', target_units_raw: '195/7', calculation: 'max(0, ceil(195/7 - 8))', recommendation_units: 20 }), // 展示值不进入精确公式。
  LEAD: base('LEAD', { inventory_units: 8, target_units_raw: '26', calculation: 'max(0, ceil(26 - 8))', recommendation_units: 18, risk: '存在断货风险', warnings: [warning('LEAD_TIME_SHORTAGE', '2026-11-23 交期内余额 -4 件，可能在补货到达前缺货')] }), // v5 任意基准日均可提交交期与备货天数对应的参考量。
} // 结束后端响应情境。
suite('详情刷新、证据、异常、空窗、窄屏与历史隔离', async () => { // 从真实地址栏逐一检验外部行为。
  const calls = [] // 记录实际请求的批次、SKU 与备货天数。
  const batches = [{ id: 1, name: '新批次', as_of_date: '2026-11-19', imported_at: '2026-11-20T00:00:00Z', sku_count: 8, record_counts: {}, is_current: false }, { id: 2, name: '历史批次', as_of_date: '2026-10-19', imported_at: '2026-10-20T00:00:00Z', sku_count: 1, record_counts: {}, is_current: true }] // 当前批次为二，直接打开一时应保持历史上下文。
  const backend = createServer(async (request, response) => { // 只用测试双端点提供受控数据。
    const url = new URL(request.url, 'http://127.0.0.1') // 请求路径按实际 URL 解析。
    const send = (status, payload) => { response.writeHead(status, { 'Content-Type': 'application/json' }); response.end(JSON.stringify(payload)) } // 写出 HTTP JSON。
    if (url.pathname === '/api/auth/me') { send(200, ok({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf' })); return } // 模拟已登录用户。
    if (url.pathname === '/api/import-batches') { send(200, ok({ items: batches, current_batch_id: 2 })); return } // 历史批次和当前指针同时可见。
    const match = url.pathname.match(/^\/api\/batches\/(\d+)\/skus\/([^/]+)$/) // 详情必须显式携带批次和 SKU。
    if (match) { const id = Number(match[1]); const code = decodeURIComponent(match[2]); calls.push({ id, code, stock_days: url.searchParams.get('stock_days') }); if (code === 'SLOW') await new Promise((resolve) => setTimeout(resolve, 800)); const data = id === 1 ? code === 'LEAD' && url.searchParams.get('stock_days') === '10' ? base('LEAD', { stock_days: 10, target_days: 16, target_end_date: '2026-11-25', target_units_raw: '32', calculation: 'max(0, ceil(32 - 8))', recommendation_units: 24 }) : examples[code] : code === 'GAP' ? base('GAP', { batch_id: 2, as_of_date: '2026-10-19', inventory_units: 26, risk: '库存充足', recommendation_units: 0, coverage_days_display: '约 13 天', calculation: 'max(0, ceil(26 - 26))' }) : null; if (data) send(200, ok(data)); else send(404, { error: { code: 'NOT_FOUND', message: '批次或 SKU 不存在' } }); return } // 同名 SKU 在两个批次返回不同事实，跨批次不存在仍 404。
    send(404, { error: { code: 'NOT_FOUND', message: '未找到接口' } }) // 不伪造其他路由。
  }) // 结束受控后端。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 避免占用真实 API 端口。
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_TEST_PORT: '0', VITE_API_TARGET: `http://127.0.0.1:${backend.address().port}` }, stdio: ['ignore', 'pipe', 'pipe'] }) // 启动真实 Vue 应用。
  let logs = '' // 保留服务器启动异常。
  vite.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 读取实际随机端口。
  vite.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 保留启动报错。
  let browser // 最终必须关闭浏览器。
  try { // 所有断言在一个真实会话内运行。
    const started = Date.now() // 控制等待服务器的期限。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && vite.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50)) // 等待 Vite 监听成功。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 提取浏览器入口。
    assert.ok(address, `Vite 启动失败：${logs}`) // 启动失败不能被跳过。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 使用 Chrome 真正渲染组件。
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } }) // 手机视口检验阅读顺序和溢出。
    const open = async (batch, code) => { await page.goto(`${address}batches/${batch}/skus/${code}`); await page.getByRole('heading', { name: 'SKU 决策详情' }).waitFor(); await page.getByText(`SKU ${code} ·`).waitFor() } // 导航直到目标 SKU 真实可见。
    await open(1, 'GAP') // 从 URL 直达非当前批次。
    await page.reload() // 刷新后仍须恢复同一历史快照。
    await page.getByText('SKU GAP ·').waitFor() // 等待刷新完成的详情。
    await page.waitForFunction(() => document.querySelector('.decision-hero')?.textContent?.includes('0'))
    assert.ok(calls.some((call) => call.id === 1 && call.code === 'GAP' && call.stock_days === null)) // 默认参数由服务端取 7；编辑后显式传参。
    const batchHeader = page.locator('.decision-heading') // 批次名称与基准日改为分区呈现，仍须属于 URL 中的历史批次。
    await batchHeader.getByRole('heading', { name: '新批次' }).waitFor() // 不用全局当前批次二替换旧快照。
    await batchHeader.locator('.batch-hero-code').getByText('BATCH #0001', { exact: false }).waitFor() // 批次编号与路径一致。
    assert.equal(await batchHeader.getByText('历史批次', { exact: true }).count(), 0) // 当前批次名称不能混入历史详情。
    await batchHeader.locator('.batch-hero-facts').getByText('2026-11-19', { exact: false }).waitFor() // 以该批次数据基准日显示快照。
    assert.equal(await page.locator('.decision-evidence .decision-section h2').first().textContent(), '决策建议 · 人工复核') // 操作作为第一个节点。
    assert.equal(await page.locator('.decision-hero').textContent().then((text) => text.trim()), '0 件') // 零建议仍作为真实建议而非缺失。
    assert.equal(await page.locator('.decision-target').count(), 1)
    assert.equal(await page.getByLabel('备货天数（默认 7 天）').count(), 1)
    assert.equal(await page.locator('.decision-reference dt').filter({ hasText: '计算参数' }).count(), 1)
    assert.equal(await page.locator('.review-note-templates button').count(), 0) // 正常建议不提供核查短语。
    assert.equal(await page.locator('.decision-evidence .decision-section').first().evaluate((element) => getComputedStyle(element).borderTopStyle), 'none') // 节点流不依赖卡片边框。
    assert.equal(await page.locator('.decision-section-head').first().evaluate((element) => getComputedStyle(element).backgroundColor), 'rgb(207, 254, 234)') // 节点标题使用选中表面区分模块。
    const actionStyle = await page.locator('.decision-action-card').evaluate((element) => { const style = getComputedStyle(element); return { marginLeft: style.marginLeft, border: style.borderTopStyle, background: style.backgroundColor } })
    assert.deepEqual(actionStyle, { marginLeft: '0px', border: 'none', background: 'rgba(0, 0, 0, 0)' }) // 复核区处于时间轴内容区内，不再绘制额外底色或边框。
    for (const selector of ['.decision-time', '.decision-section-body', '.decision-reference']) assert.equal(await page.locator(selector).first().evaluate((element) => getComputedStyle(element).paddingLeft), '12px') // 三处内容统一左侧内边距。
    assert.equal(await page.locator('.decision-history').evaluate((element) => getComputedStyle(element).borderBottomStyle), 'none') // 复核历史末尾没有虚线。
    await page.locator('.decision-sales svg').waitFor() // 销量由原始日期绘制为 SVG 折线图。
    assert.equal(await page.locator('.decision-sales').getByText(/有效天数（其中推定零销量）|按零补齐或缺行|断货天数/).count(), 0) // 不恢复销售汇总指标行。
    assert.equal(await page.locator('.decision-sales').getByText(/◇ 空心菱形|● 实心圆点/).count(), 0) // 不恢复图例说明。
    assert.equal(await page.locator('.decision-sales .sales-dot').count(), 0) // 折线图不绘制可见圆点。
    assert.equal(await page.locator('.decision-sales .sales-hit').count(), 14) // 每个有效日期仍有可聚焦热区。
    assert.equal(await page.locator('.decision-sales .sales-line').count(), 1) // 连续记录形成一条趋势线。
    assert.deepEqual(await page.locator('.decision-sales .sales-grid').evaluateAll((lines) => lines.map((line) => Number(line.getAttribute('y1')))), [28, 64, 100]) // 网格线从 53 收紧至 36 单位间隔。
    assert.equal(await page.locator('.decision-sales svg').getAttribute('viewBox'), '0 0 640 130') // 图高一同收紧，不截断日期标签。
    await page.locator('.decision-sales svg').getByText('销量（件）').waitFor() // 纵轴标明件数单位。
    await page.locator('.decision-sales svg').getByText('11/19').waitFor() // 横轴日期使用月/日。
    assert.equal(await page.locator('.decision-section').first().evaluate((element) => getComputedStyle(element).paddingLeft), '0px') // 节点内容无需左内边距。
    assert.equal(await page.locator('.decision-section').first().evaluate((element) => getComputedStyle(element).marginLeft), '24px') // 整段与轴线保持间距。
    assert.equal(await page.locator('.decision-evidence').evaluate((element) => getComputedStyle(element, '::before').width), '1px') // 短横线轴宽一像素。
    assert.ok(await page.locator('.decision-section').first().evaluate((element) => element.querySelector('.decision-section-head')?.compareDocumentPosition(element.querySelector('.decision-time')) & 4)) // 日期排在标题后。
    await page.locator('.decision-sales .sales-hit').first().focus()
    await page.getByText('2026-11-06 · 2 件（有效日）').waitFor() // 键盘也能读出具体日期与销量。
    await page.locator('.decision-ai').getByRole('heading', { name: 'AI 助手' }).waitFor() // 助手始终可见，不再依赖折叠按钮。
    await page.locator('.decision-stock').getByText('库存', { exact: false }).first().waitFor() // 库存先于复核显示。
    await page.getByText('约 2.00', { exact: false }).first().waitFor() // 详情与列表均显示两位小数。
    await page.getByText('约 13 天').first().waitFor() // 覆盖天数仅呈现整数。
    assert.equal(await page.locator('.decision-disclosure').first().getAttribute('open'), null) // 原始记录和公式默认收起。
    const formulaDisclosure = page.locator('.decision-reference .decision-disclosure')
    await formulaDisclosure.locator('summary').focus()
    await page.keyboard.press('Enter') // 键盘展开原生详情以检验可访问的精确公式。
    assert.equal(await formulaDisclosure.getAttribute('open'), '') // 必须真实展开，而不只检索隐藏 DOM。
    await formulaDisclosure.getByText('max(0, ceil(26 - 26))', { exact: false }).waitFor() // 真实计算过程按需展开后可核对。
    assert.equal(await page.locator('.decision-reference dt').filter({ hasText: '在途记录' }).count(), 0) // 新规则不展示旧在途账本。
    await page.getByText('交期内余额 -2 件，可能在补货到达前缺货').first().waitFor() // 零建议与库存风险提示可并存。
    await page.locator('.decision-ai').getByRole('textbox', { name: '提问' }).waitFor() // 即使历史接口不可用，助手始终提供真实提问入口。
    assert.equal(await page.locator('.decision-ai').getByRole('button', { name: /AI 助手收起|AI 助手展开/ }).count(), 0) // 常驻助手不再提供折叠操作。
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) // 整页在手机上不横向溢出。
    assert.ok(await page.evaluate(() => document.querySelector('.decision-evidence').getBoundingClientRect().top < document.querySelector('.decision-ai').getBoundingClientRect().top)) // 窄屏证据优先于 AI。
    await open(1, 'SIX') // 有效日不足是业务数据状态，而不是请求失败。
    await page.getByText('有效销售日仅 6 天', { exact: false }).first().waitFor() // 不足七天给出明确原因。
    assert.equal(await page.locator('.decision-hero').textContent().then((text) => text.trim()), '人工介入') // null 建议不能冒充零件。
    assert.equal(await page.getByText('实际计算：', { exact: false }).count(), 0) // 无建议时没有伪计算式。
    assert.equal(await page.locator('.decision-target').count(), 0)
    assert.equal(await page.getByLabel('备货天数（默认 7 天）').count(), 0)
    assert.equal(await page.locator('.decision-reference dt').filter({ hasText: '计算参数' }).count(), 0)
    assert.equal(await page.getByText('查看建议公式与精确计算依据').count(), 0)
    assert.equal(await page.locator('.review-note-templates button').count(), 3) // 无建议时提供常用核查短语。
    await open(1, 'MISSING') // 缺库存不可当成零库存。
    await page.getByText('—（缺库存记录）').waitFor() // 用文字说明需要补齐库存。
    await page.getByText('缺少该 SKU 的库存记录', { exact: false }).first().waitFor() // 阻断原因可见。
    await open(1, 'ZERO') // 零销量仍有有效销售日。
    await page.getByText('均值参考性弱', { exact: false }).first().waitFor() // 不误判为缺数据。
    await page.getByText('有效日总销量为零', { exact: false }).first().waitFor() // 明确无法产生确定建议。
    await open(1, 'SEASON') // 特殊经营状态不可自动建议。
    await page.locator('.decision-heading .batch-hero-tags').getByText('季末', { exact: true }).waitFor() // 经营状态展示中文而非代码。
    await page.locator('.decision-alerts').getByText('经营状态为季末，请人工核查', { exact: true }).waitFor() // 风险提示与列表使用相同中文映射。
    assert.equal(await page.getByText('season_end', { exact: false }).count(), 0) // 详情不泄露英文状态代码。
    assert.equal(await page.locator('.decision-hero').textContent().then((text) => text.trim()), '人工介入') // 季末不补零。
    await open(1, 'EMPTY') // 显式零库存是有效数据。
    await page.getByText('少于 1 天').first().waitFor() // 覆盖天数使用服务端整数语义。
    await page.getByText('26 件', { exact: true }).last().waitFor() // 系统建议可确定为十二件。
    await open(1, 'FRACTION') // 使用非整数平均销量检查原值和可见整数。
    await page.getByText('约 2.14', { exact: false }).first().waitFor() // 列表与详情使用同一两位小数口径。
    assert.equal(await page.locator('.decision-sales .decision-statement').innerText().then((text) => text.includes('2.14 件/天')), true) // 日均单位保持件/天。
    await page.getByText('约 3 天').first().waitFor() // 可见覆盖不得出现小数。
    await page.locator('summary').filter({ hasText: '查看建议公式与精确计算依据' }).click()
    await page.getByText('max(0, ceil(195/7 - 8))', { exact: false }).waitFor() // 展开后公式仍使用未取整日均。
    await open(1, 'LEAD') // 任意基准日保留只读参考量与唯一最终量输入。
    await page.getByText('交期目标').first().waitFor()
    assert.equal(await page.getByLabel('最终补货量（件）').inputValue(), '18') // 最终量由服务端参考量预填。
    assert.equal(await page.getByText('系统参考补货量（只读）').count(), 0) // 主建议已展示，不再重复只读参考量。
    const inputs = page.locator('.review-amounts .decision-input-field')
    assert.equal(await inputs.count(), 2) // 两个关键输入位于同一组。
    await page.setViewportSize({ width: 1100, height: 844 })
    assert.equal(await inputs.evaluateAll((fields) => fields[0].getBoundingClientRect().top === fields[1].getBoundingClientRect().top), true) // 桌面并排展示。
    await page.setViewportSize({ width: 390, height: 844 })
    assert.equal(await page.locator('.review-amounts').getByText('件', { exact: true }).count(), 0) // 最终量标签已含单位，输入框下不重复。
    assert.equal(await page.locator('#review-units').evaluate((input) => { const style = getComputedStyle(input); return style.borderRadius === '9px' && parseFloat(style.fontSize) >= 20 && parseFloat(style.width) > 130 }), true) // 与筛选输入框共用边框与焦点语义，数字更醒目。
    assert.equal(await page.getByRole('button', { name: '确认参考量并保存' }).count(), 1)
    assert.equal(await page.getByRole('radio').count(), 0) // 新版无确认/调整单选框。
    await page.getByLabel('备货天数（默认 7 天）').fill('10') // 修改后由服务端重算。
    await page.getByText('24 件', { exact: true }).last().waitFor()
    assert.deepEqual(calls.filter((call) => call.code === 'LEAD' && call.stock_days !== null).at(-1), { id: 1, code: 'LEAD', stock_days: '10' })
    assert.equal(await page.getByLabel('最终补货量（件）').inputValue(), '24')
    await page.getByText('交期 6 天 + 备货 10 天').waitFor()
    await page.getByLabel('备货天数（默认 7 天）').fill('0')
    await page.getByText('备货天数必须为 1 至 365 的整数').waitFor()
    assert.equal(await page.getByRole('button', { name: '确认参考量并保存' }).isDisabled(), true)
    await page.getByLabel('备货天数（默认 7 天）').fill('7')
    await page.waitForFunction(() => document.querySelector('#review-units')?.value === '18')
    assert.equal(await page.getByLabel('最终补货量（件）').inputValue(), '18')
    await open(1, 'ZERO') // 无确定建议时仍可留下核查备注。
    assert.equal(await page.locator('.review-form').count(), 1) // 任意日均可复核，不再因计划日门禁隐藏表单。
    assert.equal(await page.getByRole('button', { name: '保存核查备注' }).count(), 1)
    assert.equal(await page.getByLabel('最终补货量（件）').count(), 0) // 无参考量时不出现数量输入。
    await open(2, 'GAP') // 相同 SKU 换批次要读取另一份快照。
    await batchHeader.getByRole('heading', { name: '历史批次' }).waitFor() // 新批次名称应与路径批次变化。
    await batchHeader.locator('.batch-hero-code').getByText('BATCH #0002', { exact: false }).waitFor() // 编号跟随明确批次。
    await batchHeader.locator('.batch-hero-facts').getByText('2026-10-19', { exact: false }).waitFor() // 基准日属于路径批次。
    await page.getByText('约 13 天').first().waitFor() // 不残留旧批次覆盖。
    assert.equal(await page.getByText('在途 T-1', { exact: false }).count(), 0) // 页面不再呈现旧供给明细。
    await page.goto(`${address}batches/2/skus/EMPTY`) // 同名在旧批次不存在。
    await page.getByText('批次或 SKU 不存在').waitFor() // 跨批次访问明确 404。
    assert.equal(await page.getByText('少于 1 天').count(), 0) // 错误页不残留前一详情。
    await page.goto(`${address}batches/1/skus/SLOW`) // 制造一次迟到详情请求。
    await page.getByText('正在读取 SKU 决策证据').waitFor() // 确认旧请求还在进行。
    await page.goto(`${address}batches/1/skus/GAP`) // 导航到另一个 SKU。
    await page.getByText('SKU GAP ·').waitFor() // 新详情先显示。
    await new Promise((resolve) => setTimeout(resolve, 1000)) // 迟到响应返回后再次确认内容。
    assert.equal(await page.getByText('SKU SLOW ·').count(), 0) // 旧请求不得写回新详情。
  } finally { // 成败均清理子进程和监听端口。
    await browser?.close() // 释放 Chrome。
    vite.kill() // 停止开发服务器。
    await new Promise((resolve) => backend.close(resolve)) // 关闭替身接口。
  } // 结束资源清理。
}) // 结束详情浏览器验收。
