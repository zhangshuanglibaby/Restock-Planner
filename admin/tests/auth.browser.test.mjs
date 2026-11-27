// 第十一步：用受控的同源后端替身，从真实浏览器验证整个登录交互。
import assert from 'node:assert/strict' // 外部行为与请求头使用明确断言。
import { spawn } from 'node:child_process' // 每组测试独立运行 Vite。
import { existsSync } from 'node:fs' // 没有本机 Chrome 时跳过浏览器测试。
import { createServer } from 'node:http' // 模拟真实 cookie、CSRF 和服务端会话。
import test from 'node:test' // 复用项目现有 Node 测试运行器。
import { chromium } from 'playwright-core' // 操作真实浏览器页面。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 本机浏览器地址与主题测试一致。
const suite = existsSync(chrome) ? test : test.skip // 没有浏览器也允许颜色测试运行。
suite('登录、刷新、守卫、错误与 CSRF 的浏览器行为', async () => { // 整个流程复用同一个后端替身。
  let valid = false // 记录 cookie 对应的会话是否仍生效。
  let unavailable = false // 模拟登录服务不可用。
  let delayed = false // 模拟提交中的慢请求。
  let loginCalls = 0 // 检查重复提交不会触发第二次登录。
  let logoutCsrf = '' // 核对退出时自动附带防伪值。
  const backend = createServer(async (request, response) => { // 仅实现本任务所用的认证契约。
    const path = request.url // 取出被代理请求的实际路径。
    const cookie = request.headers.cookie ?? '' // 浏览器发送 HttpOnly 会话 cookie。
    const authorized = valid && cookie.includes('session=browser-test') // 已撤销的 cookie 不再有效。
    const reply = (status, payload) => { response.writeHead(status, { 'Content-Type': 'application/json', 'X-Request-ID': 'auth-test-id' }); response.end(JSON.stringify(payload)) } // 返回后端约定格式与请求 ID。
    if (path === '/api/auth/me') { // 刷新时只能依赖服务端会话恢复。
      reply(authorized ? 200 : 401, authorized ? { data: { id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf-browser' }, meta: { request_id: 'auth-test-id' } } : { error: { code: 'UNAUTHORIZED', message: '请先登录' }, request_id: 'auth-test-id' }) // 始终给出明确身份结果。
      return // me 不需要继续处理。
    } // 结束身份查询。
    if (path === '/api/auth/login') { // 根据用户输入签发或拒绝会话。
      loginCalls += 1 // 每次网络请求只计数一次。
      if (delayed) await new Promise((resolve) => setTimeout(resolve, 350)) // 使按钮禁用状态可被浏览器观察。
      if (unavailable) { reply(503, { error: { code: 'HTTP_ERROR', message: '服务暂不可用' }, request_id: 'auth-test-id' }); return } // 服务失败不当作密码错误。
      let raw = '' // 读取浏览器发送的 JSON 请求体。
      for await (const chunk of request) raw += chunk // 汇集用户名密码供本地测试比较。
      const input = JSON.parse(raw) // 仅在测试进程内解析输入。
      if (input.username !== 'operator' || input.password !== 'valid-pass') { reply(401, { error: { code: 'UNAUTHORIZED', message: '账号或密码错误' }, request_id: 'auth-test-id' }); return } // 不返回账号存在信息。
      valid = true // 标记服务端会话有效。
      response.setHeader('Set-Cookie', 'session=browser-test; HttpOnly; SameSite=Lax; Path=/') // 使用真正的浏览器 cookie。
      reply(200, { data: { id: 1, username: 'operator', role: 'admin', csrf_token: 'csrf-browser' }, meta: { request_id: 'auth-test-id' } }) // 返回内存 CSRF。
      return // 结束登录处理。
    } // 结束登录接口。
    if (path === '/api/auth/logout') { // 验证统一请求层的防伪请求头。
      logoutCsrf = request.headers['x-csrf-token'] ?? '' // 保存收到的防伪值以供断言。
      if (!authorized || logoutCsrf !== 'csrf-browser') { reply(403, { error: { code: 'CSRF_INVALID', message: '防伪令牌无效' }, request_id: 'auth-test-id' }); return } // 防伪错误不能撤销会话。
      valid = false // 后端撤销票据。
      response.setHeader('Set-Cookie', 'session=; Max-Age=0; Path=/') // 清理浏览器 cookie。
      reply(200, { data: { logged_out: true }, meta: { request_id: 'auth-test-id' } }) // 退出成功。
      return // 结束退出处理。
    } // 结束退出接口。
    reply(404, { error: { code: 'NOT_FOUND', message: '未找到' }, request_id: 'auth-test-id' }) // 避免未定义接口伪成功。
  }) // 结束认证替身。
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve)) // 分配独立本地端口。
  const port = backend.address().port // 读取实际端口作为代理目标。
  const server = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_API_TARGET: `http://127.0.0.1:${port}`, VITE_TEST_PORT: '0' }, stdio: ['ignore', 'pipe', 'pipe'] }) // 启动真实前端并指向受控后端。
  let logs = '' // 收集 Vite 输出获取页面 URL。
  server.stdout.on('data', (chunk) => { logs += chunk.toString() }) // 读取服务启动信息。
  server.stderr.on('data', (chunk) => { logs += chunk.toString() }) // 保存错误以供断言失败定位。
  let browser // 浏览器将在 finally 释放。
  try { // 无论断言结果如何清理资源。
    const started = Date.now() // 限制启动等待时间。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && server.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50)) // 等待 Vite 就绪。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 从输出中提取页面地址。
    assert.ok(address, `Vite 启动失败：${logs}`) // 无法启动时直接失败。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 真正渲染 Vue 与图标。
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } }) // 同时检查窄屏布局。
    await page.goto(`${address}workspace?from=link`) // 未登录时直接访问受保护路由。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 等待 me 与守卫完成。
    assert.equal(new URL(page.url()).searchParams.get('redirect'), '/workspace?from=link') // 原路径和 query 均保留。
    assert.equal(await page.locator('.login-mark').count(), 0) // 卡片不再重复左侧的平台标题。
    assert.equal(await page.locator('.login-form svg').count(), 3) // 输入框与密码显隐图标继续保留。
    assert.ok(await page.locator('#password').locator('xpath=..').locator('.el-input__prefix svg.lucide-lock').count()) // 密码输入框前缀是 Lock 图标。
    assert.equal(await page.locator('.login-panel h1').evaluate((element) => getComputedStyle(element).marginTop), '0px') // 欢迎标题无上边距。
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) // 手机宽度不能整页溢出。
    assert.equal(await page.locator('.login-page').evaluate((element) => getComputedStyle(element).backgroundImage), 'none') // 整页不再铺插画，左右分栏各自绘制背景。
    assert.ok(await page.locator('.login-panel').evaluate((element) => getComputedStyle(element).backgroundImage.includes('logo-bg'))) // 底图只铺在右侧登录面板。
    assert.ok(await page.locator('.login-banner').evaluate((element) => getComputedStyle(element).backgroundImage.includes('bg-curcle') && getComputedStyle(element).backgroundImage.includes('linear-gradient'))) // 左侧插画背景叠加品牌渐变。
    assert.equal(await page.locator('.login-banner-copy p').evaluate((element) => getComputedStyle(element).marginTop), '8px') // 品牌副标题与主标题保持间距。
    await page.setViewportSize({ width: 1440, height: 900 }) // 桌面检查两列和表单相对位置。
    const banner = await page.locator('.login-banner').boundingBox()
    const panel = await page.locator('.login-panel').boundingBox()
    const formBody = await page.locator('.login-panel-body').boundingBox()
    assert.ok(banner && panel && formBody && Math.abs(banner.width / 1440 - .4) < .01 && Math.abs(panel.width / 1440 - .6) < .01 && Math.abs(panel.x - banner.width) < 1) // 桌面左四成展示、右六成登录。
    assert.ok(formBody.width <= 400 && Math.abs(formBody.x + formBody.width / 2 - (panel.x + panel.width / 2)) < 2 && Math.abs(formBody.y + formBody.height / 2 - 450) < 30) // 表单在右侧列内居中。
    const submitStyle = await page.locator('.login-submit').evaluate((element) => { const style = getComputedStyle(element); return { color: style.color, spacing: parseFloat(style.letterSpacing), size: parseFloat(style.fontSize) } })
    assert.equal(submitStyle.color, 'rgb(255, 255, 255)') // 登录按钮保持白字。
    assert.ok(Math.abs(submitStyle.spacing / submitStyle.size - .18) < .01) // 字距随实际字体大小按 .18em 缩放。
    await page.setViewportSize({ width: 390, height: 844 }) // 恢复窄屏继续走登录流程。
    const mobilePanel = await page.locator('.login-panel').boundingBox()
    const mobileForm = await page.locator('.login-panel-body').boundingBox()
    assert.ok(mobilePanel && mobileForm && Math.abs(mobileForm.x + mobileForm.width / 2 - (mobilePanel.x + mobilePanel.width / 2)) < 2) // 窄屏表单仍在右侧分栏内居中。
    await page.getByRole('button', { name: '登录' }).click() // 空输入首先触发表单校验。
    await page.getByText('请输入账号').waitFor() // 账号为空显示提示。
    await page.getByText('密码至少 6 位').waitFor() // 短密码显示提示。
    assert.equal(loginCalls, 0) // 客户端错误不得触发网络请求。
    await page.getByRole('textbox', { name: '账号' }).fill('operator') // 使用测试账号。
    await page.locator('input[name="password"]').fill('invalid-pass') // 首次提交无效凭据。
    assert.equal(await page.locator('input[name="password"]').getAttribute('type'), 'password') // 密码初始隐藏。
    await page.getByRole('button', { name: '显示密码' }).click()
    assert.equal(await page.locator('input[name="password"]').getAttribute('type'), 'text') // 显示按钮切换输入类型。
    await page.getByRole('button', { name: '隐藏密码' }).click()
    assert.equal(await page.locator('input[name="password"]').getAttribute('type'), 'password') // 隐藏按钮恢复密码遮蔽。
    await page.getByRole('button', { name: '登录' }).click() // 模拟错误密码。
    await page.getByRole('alert').filter({ hasText: '账号或密码错误' }).waitFor() // 不展示服务端原始敏感错误。
    unavailable = true // 下次请求模拟服务不可用。
    await page.getByRole('button', { name: '登录' }).click() // 原输入保持可重试。
    await page.getByRole('alert').filter({ hasText: '服务不可用' }).waitFor() // 连接错误提示不同于凭据错误。
    unavailable = false // 恢复服务以验证重试。
    delayed = true // 模拟较慢的登录。
    await page.locator('input[name="password"]').fill('valid-pass') // 输入正确凭据。
    await page.getByRole('button', { name: '登录' }).click() // 开始登录。
    await page.getByRole('button', { name: '登录中…' }).waitFor() // 页面进入提交状态。
    assert.equal(await page.getByRole('button', { name: '登录中…' }).isDisabled(), true) // 请求期间不可重复提交。
    await page.getByRole('heading', { name: '补货工作台' }).waitFor() // 登录成功进入原目标。
    assert.ok(page.url().endsWith('/workspace?from=link')) // 登录后恢复原路径。
    assert.equal(loginCalls, 3) // 凭据错误、服务失败、成功各只提交一次。
    await page.reload() // 清空所有 Vue 内存状态。
    await page.getByText('账号：operator').waitFor() // 使用 cookie + me 恢复身份。
    assert.equal(await page.locator('a.app-nav-link svg').count(), 4) // 四个业务导航链接均使用真实 SVG 图标。
    assert.equal(await page.locator('.app-nav-logout svg.lucide-log-out').count(), 1) // 退出操作独立使用 LogOut 图标。
    await page.getByRole('button', { name: '退出登录' }).click() // 退出调用后端写接口。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 退出后返回登录。
    assert.equal(logoutCsrf, 'csrf-browser') // 刷新后的 me 恢复了写请求 CSRF。
    await page.goto(`${address}workspace`) // 已撤销 cookie 不能重新进入。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 守卫拒绝访问。
    assert.ok(page.url().includes('/login?redirect=')) // 仍保留再次登录后的目标。
    await page.getByRole('textbox', { name: '账号' }).fill('operator') // 再次登录用于验证过期分支。
    await page.locator('input[name="password"]').fill('valid-pass') // 正确凭据重新建立会话。
    await page.getByRole('button', { name: '登录' }).click() // 重新进入保护区。
    await page.getByRole('heading', { name: '补货工作台' }).waitFor() // 确认会话已生效。
    valid = false // 模拟服务端提前撤销或过期。
    await page.goto(`${address}login`) // 从已登录页主动导航时守卫也应重新核对 cookie。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 退出保护区后展示登录。
    await page.goto(`${address}workspace`) // 再次进入受保护页。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 失效会话不能进入工作台。
    await page.reload() // 刷新后 me 应继续拒绝旧 cookie。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 重新登录才可以继续访问。
  } finally { // 避免在失败时留下测试服务。
    await browser?.close() // 关闭 Chrome。
    server.kill() // 停止 Vite。
    await new Promise((resolve) => backend.close(resolve)) // 关闭后端替身。
  } // 结束资源清理。
}) // 结束浏览器验收。
