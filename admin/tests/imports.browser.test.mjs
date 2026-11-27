// 第一步：在真实浏览器与受控后端之间验证工作簿上传、错误保留和批次上下文。
import assert from 'node:assert/strict' // 明确核对外部接口与页面行为。
import { spawn } from 'node:child_process' // 启动真实 Vite 开发服务器。
import { existsSync } from 'node:fs' // 不存在浏览器时跳过自动验收。
import { createServer } from 'node:http' // 仅替换后端响应而不替换页面。
import test from 'node:test' // 沿用现有项目的测试运行器。
import { chromium } from 'playwright-core' // 用 Chrome 实际操作表单。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 与其他浏览器测试使用相同安装路径。
const suite = existsSync(chrome) ? test : test.skip // 明确区分浏览器可用与跳过。
const columns = { // 四份文件的表头严格使用产品输入契约。
  'skus.csv': 'sku_code,style_code,style_name,color,size,supplier_code,sale_status,start_sale_date\nDEMO-A,STYLE,测试款,黑,M,S,normal,2026-11-19\n', // SKU 属于当前批次。
  'daily_sales.csv': 'sku_code,sale_date,sold_units,stockout\nDEMO-A,2026-11-19,2,false\n', // 销售日期落在基准日窗口内。
  'inventory.csv': 'sku_code,available_units\nDEMO-A,8\n', // 初批库存用于区分后续批次。
  'suppliers.csv': 'supplier_code,supplier_name,lead_time_days\nS,测试供应商,6\n', // v4 供应商仅交期三列。
} // 结束上传样本。
const reply = (response, status, payload) => { response.writeHead(status, { 'Content-Type': 'application/json', 'X-Request-ID': 'imports-browser-test' }); response.end(JSON.stringify(payload)) } // 包装与 FastAPI 一致的 JSON 响应。
const ok = (data, meta = {}) => ({ data, meta: { request_id: 'imports-browser-test', ...meta } }) // 成功响应有 data 和分页元信息。
const fail = (status, code, message, details) => ({ error: { code, message, ...(details ? { details } : {}) }, request_id: 'imports-browser-test' }) // 正式导入错误放在 error.details。
const summary = () => Object.fromEntries(Object.entries(columns).map(([file, content]) => [file, { file, total_rows: content.trimEnd().split('\n').length - 1, valid_rows: content.trimEnd().split('\n').length - 1, error_rows: 0 }])) // 摘要遵循服务端的逐文件格式。
async function uploadFiles(page) { // 单个工作簿通过原生文件输入上传。
  await page.getByLabel('选择 Excel 工作簿').setInputFiles({ name: 'import.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('mock workbook') })
}
suite('Excel 预检、复检失败、服务故障与历史批次切换', async () => { // 在一个隔离浏览器会话内验证完整操作路径。
  const batches = [] // 模拟服务端保存的独立历史批次。
  let currentId = null // 初始无批次以检查空状态入口。
  let validationCalls = 0 // 确认缺少文件不会发出预检请求。
  let importCalls = 0 // 检查失败重试是否重新调用正式导入。
  let switchCalls = 0 // 防止重复点击产生重复切换请求。
  let failNextImport = true // 首次正式导入模拟复检发现阻断性错误。
  let invalidPreflight = false // 单独模拟预检正常响应中的阻断错误。
  let slowValidation = false // 单独模拟服务暂不可用。
  let delaySwitch = false // 人为放慢切换以验证重复点击保护。
  const backend = createServer(async (request, response) => { // 替身仅实现已有后端公开的接口契约。
    const url = new URL(request.url, 'http://127.0.0.1') // 解析浏览器访问的本地 API 路径。
    const path = url.pathname // 忽略列表参数时仍按路径分发。
    if (path === '/api/auth/me') { reply(response, 200, ok({ id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf-imports' })); return } // 页面刷新也恢复有效会话。
    if (path === '/api/import-batches' && request.method === 'GET') { // 批次分页列表返回当前指针及对应记录。
      const page = Number(url.searchParams.get('page') || 1) // 与正式接口一样使用一开始的页码。
      const pageSize = Number(url.searchParams.get('page_size') || 20) // 不改变服务器决定的总数。
      const items = batches.toReversed().slice((page - 1) * pageSize, page * pageSize).map((batch) => ({ ...batch, is_current: batch.id === currentId })) // 为每个批次添加当前状态。
      reply(response, 200, ok({ items, current_batch_id: currentId }, { page, page_size: pageSize, total: batches.length })) // 与 FastAPI 的 data/meta 形状一致。
      return // 完成列表查询。
    } // 结束批次列表。
    if (path === '/api/import-batches/workbook/inspect' && request.method === 'POST') {
      reply(response, 200, ok({ as_of_date: '2026-11-19', issues: [] }))
      return
    }
    if (path === '/api/import-batches/workbook/validate' && request.method === 'POST') { // 预检只返回数据而不创建批次。
      validationCalls += 1 // 统计实际的预检网络调用。
      let raw = ''; for await (const chunk of request) raw += chunk.toString()
      assert.ok(raw.includes('name="workbook"; filename="import.xlsx"'))
      assert.ok(raw.includes('name="as_of_date"') && !raw.includes('name="safety_days"')) // v4 表单不得提交旧版安全天数。
      if (slowValidation) { slowValidation = false; reply(response, 503, fail(503, 'SERVICE_UNAVAILABLE', '预检服务暂不可用，请重试')); return } // 网络服务故障不改变历史，随后可重试。
      if (invalidPreflight) { // 正常的 HTTP 200 预检也可携带阻断错误。
        invalidPreflight = false // 用户更正后再次预检可以成功。
        reply(response, 200, ok({ valid: false, files: summary(), issues: [{ file: '每日销售', row: 2, field: 'sold_units', code: 'INVALID_INTEGER', message: '销量必须为非负整数' }] })) // 使用后端真实的文件、行、字段、原因结构。
        return // 预检错误不创建批次。
      } // 结束无副作用预检失败。
      reply(response, 200, ok({ valid: true, files: summary(), issues: [] })) // 四表工作簿可通过预检。
      return // 结束预检处理。
    } // 结束预检分支。
    if (path === '/api/import-batches/workbook' && request.method === 'POST') { // 正式导入重新检查请求而不是沿用旧预检。
      importCalls += 1 // 每次正式提交分别计数。
      let raw = '' // 读取 multipart 文本以核对本次批次名称。
      for await (const chunk of request) raw += chunk.toString() // 文本断言仅供构造样本使用。
      if (!request.headers['x-csrf-token'] || !raw.includes('name="workbook"; filename="import.xlsx"')) { reply(response, 403, fail(403, 'CSRF_INVALID', '上传请求不合法')); return } // 确认页面发出真正带防伪头的单文件表单。
      if (failNextImport) { // 后端复检即使预检成功也可以阻断正式入库。
        failNextImport = false // 修正后重试允许成功。
        reply(response, 422, fail(422, 'IMPORT_INVALID', '工作簿校验失败，未导入批次', [{ file: '当前库存', row: 2, field: 'available_units', code: 'INVALID_INTEGER', message: '库存件数必须为非负整数' }])) // 保留文件、行、字段与原因。
        return // 故障不写入历史也不更换指针。
      } // 结束复检失败。
      const name = raw.includes('第二批') ? '第二批' : '第一批' // 仅从表单上传的真实名称识别测试批次。
      const id = batches.length + 1 // 为每批分配独立编号。
      batches.push({ id, name, as_of_date: '2026-11-19', rule_version: '5', safety_days: null, imported_at: '2026-11-20T00:00:00+00:00', sku_count: 1, record_counts: Object.fromEntries(Object.entries(summary()).map(([key, value]) => [key, value.total_rows])) }) // v4 固定交期规则且不保存安全天数。
      currentId = id // 正式导入成功才自动成为当前批次。
      reply(response, 200, ok({ batch_id: id, current_batch_id: id, files: summary() })) // 返回真实接口的成功结构。
      return // 结束正式导入。
    } // 结束导入分支。
    if (path === '/api/import-batches/current' && request.method === 'PUT') { // 显式历史切换只修改当前指针。
      switchCalls += 1 // 计算双击期间是否重复调用。
      let raw = '' // 读取受保护的 JSON 请求体。
      for await (const chunk of request) raw += chunk // 收集目标批次 ID。
      if (delaySwitch) await new Promise((resolve) => setTimeout(resolve, 1500)) // 给双击留下足够长的请求中窗口。
      const id = JSON.parse(raw).batch_id // 请求参数必须是服务端历史 ID。
      if (!batches.some((batch) => batch.id === id)) { reply(response, 404, fail(404, 'NOT_FOUND', '批次不存在')); return } // 不存在的批次不能成为当前。
      currentId = id // 只在合法批次上提交指针。
      reply(response, 200, ok({ current_batch_id: id })) // 返回服务端已提交的 ID。
      return // 结束切换。
    } // 结束批次切换。
    if (/^\/api\/batches\/\d+\/skus$/.test(path) && request.method === 'GET') { // 工作台必须以当前批次 ID 获取 SKU 列表。
      const id = Number(path.split('/')[3]) // 从请求路径提取真正查询的批次。
      reply(response, 200, ok({ batch_id: id, as_of_date: '2026-11-19', items: [{ sku_code: id === 1 ? 'OLD-SKU' : 'NEW-SKU', style_name: id === 1 ? '旧款' : '新款', color: '黑', size: 'M', lead_time_days: 6, risk: '存在断货风险', review_status: '待处理', recommendation_units: 10 }] }, { page: 1, page_size: 20, total: 1 })) // 两批均标明 v4 交期并返回独立 SKU。
      return // 结束 SKU 查询。
    } // 结束工作台接口。
    reply(response, 404, fail(404, 'NOT_FOUND', '未找到接口')) // 禁止未实现接口伪成功。
  }) // 结束受控后端。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 在本机分配隔离端口。
  const port = backend.address().port // 将端口交给 Vite 同源代理。
  const server = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_API_TARGET: `http://127.0.0.1:${port}`, VITE_TEST_PORT: '0' }, stdio: ['ignore', 'pipe', 'pipe'] }) // 启动真实 Vue 页面。
  let logs = '' // 收集前端启动地址与故障定位信息。
  server.stdout.on('data', (chunk) => { logs += chunk.toString() }) // Vite 的标准输出提供端口。
  server.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 保留必要启动错误。
  let browser // finally 保证即使断言失败仍关闭浏览器。
  try { // 全部断言运行于同一浏览器上下文。
    const started = Date.now() // 限制等待开发服务器的时长。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && server.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50)) // 等待真实页面就绪。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 提取本次隔离服务地址。
    assert.ok(address, `Vite 启动失败：${logs}`) // 启动失败不能冒充浏览器验收。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 使用真正的 Chrome。
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } }) // 手机尺寸下检查表单不会整页溢出。
    await page.goto(`${address}workspace`) // 无批次时从默认工作台开始。
    await page.getByRole('link', { name: '前往导入' }).click() // 空状态必须提供直接导入入口。
    await page.getByRole('heading', { name: '导入补货数据' }).waitFor() // 确认进入受保护的导入页面。
    assert.deepEqual(await page.locator('.imports-sheet').allTextContents(), ['商品尺码', '每日销售', '当前库存', '供应商交期']) // 导入提示仅保留四张业务工作表。
    assert.equal(await page.getByText('在途补货', { exact: true }).count(), 0) // 不再把在途列为业务输入。
    assert.equal(await page.locator('.app-batch-context').count(), 0) // 顶栏不再重复展示批次上下文。
    assert.equal(await page.locator('.app-nav').evaluate((nav) => getComputedStyle(nav).backgroundImage), 'none') // 导航容器透明，露出整个应用的底图。
    assert.ok(await page.locator('.app-shell').evaluate((shell) => getComputedStyle(shell).backgroundImage.includes('layout-bg'))) // 应用外壳承载通屏底图。
    const activeNav = page.locator('.app-nav-link.router-link-exact-active') // 当前路由只激活一个业务菜单。
    assert.deepEqual(await activeNav.allTextContents(), ['数据导入']) // 导入页仅当前菜单激活。
    assert.match(await activeNav.evaluate((link) => getComputedStyle(link).backgroundImage), /linear-gradient\(140deg, rgb\(4, 228, 132\), rgb\(2, 128, 74\)\)/) // 渐变仅用于当前菜单项。
    assert.equal(await activeNav.evaluate((link) => getComputedStyle(link).color), 'rgb(255, 255, 255)') // 激活项白字与绿色背景形成对比。
    for (const width of [390, 1440]) { // 同一页面在手机和桌面尺寸检查通屏外壳与居中上传内容。
      await page.setViewportSize({ width, height: 844 })
      const layout = await page.evaluate(() => {
        const shell = document.querySelector('.app-shell').getBoundingClientRect()
        const content = document.querySelector('.app-content').getBoundingClientRect()
        const panel = document.querySelector('.app-content > .imports-page').getBoundingClientRect()
        const dropzone = document.querySelector('.imports-dropzone').getBoundingClientRect()
        return { viewport: innerWidth, shell, content, panel, dropzone, scrollWidth: document.documentElement.scrollWidth }
      })
      assert.ok(layout.shell.width >= width - 1 && layout.shell.height >= 844, `${width}px 外壳须覆盖视口`)
      assert.ok(layout.panel.width <= 1101, `${width}px 内容不超过 1100px`)
      assert.ok(Math.abs((layout.panel.left + layout.panel.right) / 2 - (layout.content.left + layout.content.right) / 2) <= 2, `${width}px 内容须在主栏居中`)
      assert.ok(layout.scrollWidth <= width, `${width}px 页面不能整体横向溢出`)
      assert.ok(layout.dropzone.width > 0 && layout.dropzone.height > 0 && layout.dropzone.left >= 0 && layout.dropzone.right <= width, `${width}px 上传落点须可见`)
      const chromeLayout = await page.evaluate(() => { const nav = document.querySelector('.app-nav').getBoundingClientRect(); const header = document.querySelector('.app-header').getBoundingClientRect(); const logout = document.querySelector('.app-nav-logout').getBoundingClientRect(); return { nav: { top: nav.top, right: nav.right, bottom: nav.bottom }, header: { left: header.left, top: header.top, background: getComputedStyle(document.querySelector('.app-header')).backgroundColor }, logout: { top: logout.top, bottom: logout.bottom, color: getComputedStyle(document.querySelector('.app-nav-logout')).color } } }) // 同时核对侧栏和顶栏的实际坐标。
      assert.equal(chromeLayout.nav.top, 0) // 导航从页面顶端开始。
      assert.equal(chromeLayout.header.background, 'rgba(0, 0, 0, 0)') // 顶栏透明，露出应用外壳底图。
      assert.equal(chromeLayout.logout.color, 'rgb(146, 43, 32)') // 退出入口以危险语义色区分业务导航。
      if (width > 600) { assert.ok(chromeLayout.header.left >= chromeLayout.nav.right); assert.ok(chromeLayout.nav.bottom >= 844); assert.ok(chromeLayout.logout.bottom > chromeLayout.nav.bottom - 40) } // 桌面顶栏在主区域居中，导航通高且退出位于底部。
      else { assert.ok(chromeLayout.logout.top >= chromeLayout.nav.top && chromeLayout.logout.bottom <= chromeLayout.nav.bottom); assert.ok(chromeLayout.header.top >= chromeLayout.nav.bottom) } // 手机导航与退出入口同处顶部横栏。
    }
    await page.setViewportSize({ width: 1440, height: 600 }) // 长导入页滚动时检查桌面侧栏是否留在视口内。
    const scrolledNav = await page.evaluate(() => { window.scrollTo(0, 500); const nav = document.querySelector('.app-nav').getBoundingClientRect(); const logout = document.querySelector('.app-nav-logout').getBoundingClientRect(); return { scrollY, top: nav.top, bottom: nav.bottom, logoutBottom: logout.bottom } })
    assert.ok(scrolledNav.scrollY > 0, '导入页须可滚动才能检验固定侧栏')
    assert.equal(scrolledNav.top, 0, '页面滚动后侧栏顶部仍须贴住视口顶部')
    assert.equal(scrolledNav.bottom, 600, '侧栏底部须贴住视口底部')
    assert.ok(scrolledNav.logoutBottom <= 600 && scrolledNav.logoutBottom > 530, '退出入口须留在视口底部')
    await page.setViewportSize({ width: 390, height: 844 }) // 后续流程仍使用手机视口。
    await page.getByRole('button', { name: '查看日期填写说明' }).click() // 用户点击日期帮助图标。
    await page.getByText('填写工作簿中库存快照对应的营业结束日期', { exact: false }).waitFor() // 解释含销售窗口及基准日期。
    assert.equal(await page.getByLabel('安全天数').count(), 0) // 新版导入仅有批次、基准日和工作簿。
    const helpSurface = await page.locator('.imports-help-popover').filter({ visible: true }).first().evaluate((element) => ({ background: getComputedStyle(element).backgroundColor, text: getComputedStyle(element).color })) // 读取实际弹层表面颜色，不仅检查 CSS 文本。
    assert.equal(helpSurface.background, 'rgb(255, 255, 255)', `帮助说明需为不透明白色底：${JSON.stringify(helpSurface)}`) // 防止穿透底下的表单与页面。
    await page.getByLabel('批次名称').fill('第一批') // 输入独立批次名称。
    await page.getByLabel('数据基准日').fill('2026-11-19') // 选择销售窗口对应的日期。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 没有选择文件先进行前端提示。
    await page.getByText('请选择一个 Excel 工作簿', { exact: false }).waitFor() // 缺失文件必须可见。
    assert.equal(validationCalls, 0) // 无文件不应向服务器提交无意义请求。
    await uploadFiles(page) // 真实选取工作簿以继续预检。
    await page.waitForFunction(() => document.querySelector('#import-date')?.value === '2026-11-19' && !document.querySelector('.imports-date-hint'))
    assert.equal(await page.getByLabel('数据基准日').inputValue(), '2026-11-19')
    assert.equal(await page.locator('.imports-date-hint').count(), 0)
    invalidPreflight = true // 首次预检先模拟服务端校验失败。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 发出完整工作簿预检请求。
    await page.getByText('销量必须为非负整数').waitFor() // 阻断原因必须来自服务端。
    await page.getByRole('row', { name: /每日销售 2 销售件数 销量必须为非负整数/ }).waitFor() // 同行展示工作表、行、中文列标题和原因。
    assert.equal(currentId, null) // 预检失败不能生成当前批次。
    assert.equal(batches.length, 0) // 预检不写入历史。
    assert.equal(await page.getByLabel('批次名称').inputValue(), '第一批') // 批次信息保留供修正。
    await page.getByText('import.xlsx', { exact: true }).waitFor() // 组件保留所选工作簿供重试。
    assert.equal(await page.getByRole('button', { name: '确认导入' }).isDisabled(), true) // 有阻断错误不能正式入库。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 模拟修正后重新预检。
    await page.getByRole('status').filter({ hasText: '检查通过，可以点击「确认导入」' }).waitFor() // 等待本轮服务端预检结果，而非始终可见的操作提示。
    await page.waitForFunction(() => getComputedStyle(document.querySelector('.imports-confirm-btn')).backgroundColor === 'rgb(2, 128, 74)') // 等待组件禁用态到启用态的颜色过渡完成。
    await page.mouse.move(0, 0) // 检查按钮刚被点击，先退出悬停态再比较默认样式。
    await page.waitForFunction(() => { const style = getComputedStyle(document.querySelector('.imports-check-btn')); return style.backgroundColor === 'rgb(255, 255, 255)' && style.color === 'rgb(24, 43, 35)' && style.borderColor === 'rgb(207, 224, 214)' })
    const buttons = await page.evaluate(() => Object.fromEntries(['imports-confirm-btn', 'imports-template-btn', 'imports-refresh-btn', 'imports-check-btn'].map((name) => {
      const style = getComputedStyle(document.querySelector(`.${name}`))
      return [name, { background: style.backgroundColor, color: style.color, border: style.borderColor, height: style.height, fontSize: style.fontSize }]
    }))) // 比较真实浏览器渲染值，避免组件库默认样式覆盖目标按钮。
    assert.deepEqual(buttons['imports-confirm-btn'], { background: 'rgb(2, 128, 74)', color: 'rgb(255, 255, 255)', border: 'rgb(2, 128, 74)', height: '40px', fontSize: '13.5px' })
    for (const name of ['imports-template-btn', 'imports-refresh-btn']) assert.deepEqual(buttons[name], { background: 'rgb(255, 255, 255)', color: 'rgb(24, 43, 35)', border: 'rgb(207, 224, 214)', height: '36px', fontSize: '13px' })
    assert.deepEqual(buttons['imports-check-btn'], { background: 'rgb(255, 255, 255)', color: 'rgb(24, 43, 35)', border: 'rgb(207, 224, 214)', height: buttons['imports-confirm-btn'].height, fontSize: buttons['imports-confirm-btn'].fontSize })
    assert.equal(validationCalls, 2) // 失败和通过均分别产生无副作用请求。
    assert.equal(await page.getByRole('heading', { name: '工作表检查结果' }).count(), 0) // 预检通过不再显示逐表统计。
    assert.equal(await page.locator('.imports-result').count(), 0) // 成功预检只保留状态反馈。
    assert.equal(await page.getByRole('button', { name: '确认导入' }).isEnabled(), true) // 检查通过后允许继续导入。
    await page.getByRole('button', { name: '确认导入' }).click() // 预检通过后正式提交再次上传。
    await page.getByText('当前库存').first().waitFor() // 服务端阻断问题对应原始文件。
    await page.getByText('可售库存').first().waitFor() // 错误列标题使用运营人员看到的 Excel 中文名称。
    await page.getByText('库存件数必须为非负整数').waitFor() // 用户可以看到实际原因。
    await page.getByText('2', { exact: true }).first().waitFor() // 用户可以定位到第二行。
    assert.equal(currentId, null) // 复检失败不会切换当前批次。
    assert.equal(batches.length, 0) // 失败不生成半批次。
    assert.equal(await page.getByLabel('批次名称').inputValue(), '第一批') // 批次信息保留供更正。
    await page.getByText('import.xlsx', { exact: true }).waitFor() // 用户仍可用原工作簿重试。
    await page.getByRole('button', { name: '确认导入' }).click() // 修正服务端条件后直接重新正式提交。
    await page.getByText('第一批').first().waitFor() // 成功导入后历史包含首批。
    assert.deepEqual(await page.locator('.imports-history-card thead th').allTextContents(), ['批次名称', '基准日', '导入时间', 'SKU 数', '状态', '操作']) // 历史表不再展示规则版本。
    assert.equal(await page.locator('.imports-history-card tbody tr').first().locator('th, td').count(), 6) // 表头和数据列数一致。
    assert.equal(importCalls, 2) // 成功与失败各调用一次真实正式接口。
    assert.equal(currentId, 1) // 服务端成功响应才更新当前指针。
    assert.ok(await page.getByText('2026-11-19').count()) // 当前批次明确展示基准日。
    await page.getByRole('status').filter({ hasText: '已经成功导入，下一步查看补货风险' }).waitFor() // 正式入库后合并成功反馈与下一步指引。
    assert.equal(await page.getByRole('link', { name: '前往补货工作台' }).getAttribute('href'), '/workspace') // 下一步入口可直接使用。
    slowValidation = true // 下一次预检模拟服务端故障。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 仍保留之前输入以便重试。
    await page.getByRole('status').filter({ hasText: '预检服务暂不可用，请重试' }).waitFor() // 用户看到服务故障而非假成功。
    assert.equal(currentId, 1) // 服务故障保持上一批次指针。
    assert.equal(await page.getByLabel('批次名称').inputValue(), '第一批') // 服务故障不清空可重试表单。
    await page.getByLabel('批次名称').fill('第二批') // 准备第二份独立批次。
    await page.getByRole('button', { name: '检查数据', exact: true }).click() // 等待服务恢复后重新检查。
    await page.getByRole('status').filter({ hasText: '检查通过，可以点击「确认导入」' }).waitFor() // 第二批也等待真实预检通过反馈。
    await page.getByRole('button', { name: '确认导入' }).click() // 成功写入第二批并自动切换。
    await page.getByText('第二批').first().waitFor() // 新批次出现在历史。
    assert.equal(currentId, 2) // 服务端指针已成为第二批。
    await page.getByRole('link', { name: '补货工作台', exact: true }).click() // 从列表观察当前批次隔离。
    await page.getByText('NEW-SKU').waitFor() // 当前列表必须使用第二批 ID 请求。
    await page.getByRole('link', { name: '数据导入' }).click() // 返回历史批次表。
    delaySwitch = true // 放慢后端响应使重复点击有观察窗口。
    const beforeSwitch = switchCalls // 记录用户点击前的请求数量。
    await page.getByRole('row', { name: /第一批/ }).getByRole('button', { name: '切换' }).dblclick() // 模拟快速重复点击同一行切换。
    await page.getByRole('heading', { name: '补货工作台' }).waitFor() // 等待服务端响应后才断言指针更新，而不是等待原本就在历史中的名称。
    assert.equal(switchCalls - beforeSwitch, 1) // 加载中不允许重复切换请求。
    assert.equal(currentId, 1) // 只有一轮服务端切换生效。
    await page.getByRole('link', { name: '补货工作台', exact: true }).click() // 再次进入列表必须使用新指针。
    await page.getByText('OLD-SKU').waitFor() // 当前列表来自第一批。
    assert.equal(await page.getByText('NEW-SKU').count(), 0) // 第二批列表不残留。
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) // 窄屏不能出现整页水平滚动。
  } finally { // 在成功与失败时都回收资源。
    await browser?.close() // 关闭浏览器及页面。
    server.kill() // 停止 Vite 子进程。
    await new Promise((resolve) => backend.close(resolve)) // 关闭测试后端监听。
  } // 结束资源回收。
}) // 结束工作簿与切换浏览器验收。
