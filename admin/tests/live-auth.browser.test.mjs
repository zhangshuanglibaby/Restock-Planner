// 第十二步：仅在显式提供本机测试凭据时，对实际 FastAPI 和 Vue 页面做端到端验证。
import assert from 'node:assert/strict' // 校验真实页面状态与后端响应。
import { existsSync } from 'node:fs' // 找不到浏览器时明确跳过。
import test from 'node:test' // 延续项目已有测试运行器。
import { chromium } from 'playwright-core' // 使用真实 Chrome 访问本地应用。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 系统浏览器位置。
const enabled = existsSync(chrome) && process.env.TEST_LOGIN_USERNAME && process.env.TEST_LOGIN_PASSWORD // 不把固定密码写进前端代码或测试文件。
const suite = enabled ? test : test.skip // 无可用的本地服务或凭据时不冒用替身结果。
suite('本地 Vue 页面与真实后端登录、me、退出联通', async () => { // 运行前需启动允许前端 Origin 的 FastAPI 与 Vite。
  const address = process.env.TEST_FRONTEND_URL ?? 'http://127.0.0.1:5173' // 默认开发页面地址。
  const browser = await chromium.launch({ executablePath: chrome, headless: true }) // 启动真正的浏览器。
  try { // 断言失败后也要关闭浏览器。
    const page = await browser.newPage() // 每轮使用隔离的 cookie 容器。
    const loginResponses = [] // 保存浏览器观察到的真实登录响应。
    page.on('response', (response) => { if (response.url().endsWith('/api/auth/login')) loginResponses.push(response) }) // 验证请求走同源代理。
    await page.goto(`${address}/workspace`) // 从受保护路由开始。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 真实 me 应拒绝未登录。
    await page.getByRole('textbox', { name: '账号' }).fill(process.env.TEST_LOGIN_USERNAME) // 输入外部提供的本地账号。
    await page.locator('input[name="password"]').fill(process.env.TEST_LOGIN_PASSWORD) // 输入仅存在测试进程的密码。
    await page.getByRole('button', { name: '登录' }).click() // 实际调用 FastAPI 登录。
    await page.getByRole('heading', { name: '补货工作台' }).waitFor() // 验证前端收到了有效身份。
    assert.equal(loginResponses.at(-1)?.status(), 200) // 后端登录接口真实成功。
    assert.ok(loginResponses.at(-1)?.headers()['x-request-id']) // 代理保留了服务端请求编号。
    const cookies = await page.context().cookies() // 从浏览器检查真实 cookie 属性。
    assert.equal(cookies.find((cookie) => cookie.name === 'session')?.httpOnly, true) // 会话不能被页面脚本读取。
    await page.reload() // 强制重新运行 me 恢复状态。
    await page.getByText(`账号：${process.env.TEST_LOGIN_USERNAME}`).waitFor() // 恢复后展示真实身份。
    const logoutResponse = page.waitForResponse((response) => response.url().endsWith('/api/auth/logout')) // 监听服务端撤销结果。
    await page.getByRole('button', { name: '退出登录' }).click() // 点击真实退出按钮。
    assert.equal((await logoutResponse).status(), 200) // 后端接受来自 me 的 CSRF 值。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 退出后恢复登录页。
    await page.goto(`${address}/workspace`) // 再次进入受保护路由。
    await page.getByRole('heading', { name: '欢迎回来' }).waitFor() // 服务端已撤销会话。
  } finally { // 保证退出前清理浏览器。
    await browser.close() // 不留下后台 Chrome 进程。
  } // 结束真实联调。
}) // 结束端到端检查。
