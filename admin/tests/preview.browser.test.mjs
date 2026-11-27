// 第一步：使用真实浏览器核对 Element Plus 最终渲染，不只检查 CSS 字符串。
import assert from 'node:assert/strict' // 失败时给出明确的预期值。
import { existsSync } from 'node:fs' // 检查本机浏览器是否可用。
import { spawn } from 'node:child_process' // 为测试独立启动 Vite 预览服务。
import test from 'node:test' // 使用 Node 自带测试运行器。
import { chromium } from 'playwright-core' // 驱动系统已安装的 Chrome，不下载新浏览器。
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' // 本地验收所用浏览器位置。
const suite = existsSync(chrome) ? test : test.skip // 缺少 Chrome 时仍可运行纯颜色契约测试。
suite('真实组件状态与窄屏无整页溢出', async () => { // 整组检查共用一个临时服务。
  const server = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '0'], { cwd: new URL('..', import.meta.url), env: { ...process.env, VITE_TEST_PORT: '0' }, stdio: ['ignore', 'pipe', 'pipe'] }) // 从项目目录启动独立预览服务。
  let logs = '' // 收集服务端启动输出以获得临时地址。
  server.stdout.on('data', (data) => { logs += data.toString() }) // 记录本地访问地址。
  server.stderr.on('data', (data) => { logs += data.toString() }) // 启动错误也保留用于排查。
  let browser // 保存浏览器实例以便最终关闭。
  try { // 即使断言失败也清理子进程。
    const started = Date.now() // 用有限时间等待 Vite 准备就绪。
    while (!logs.match(/http:\/\/127\.0\.0\.1:\d+\//) && Date.now() - started < 15000 && server.exitCode === null) await new Promise((resolve) => setTimeout(resolve, 50)) // 读取 Vite 输出中的实际端口。
    const address = logs.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0] // 从准备完成信息中提取地址。
    assert.ok(address, `预览服务未启动：${logs}`) // 服务无法启动时明确失败。
    browser = await chromium.launch({ executablePath: chrome, headless: true }) // 使用真实 Chrome 渲染组件。
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } }) // 首先模拟手机宽度。
    await page.goto(`${address}preview.html`) // 打开保留在独立路径的主题预览。
    await page.locator('.swatch').first().waitFor() // 等待 Vue 完成挂载。
    assert.equal(await page.locator('.swatch').count(), 10) // 检查十个品牌色阶确实渲染。
    const primary = page.getByRole('button', { name: '主要操作' }) // 找到真正的 Element Plus 主按钮。
    assert.equal(await primary.evaluate((element) => getComputedStyle(element).backgroundColor), 'rgb(3, 178, 103)') // 默认品牌 600 绿底配深色文字。
    await primary.hover() // 使用真实指针触发悬停态。
    await page.waitForFunction(() => getComputedStyle(document.querySelector('.el-button--primary:not(.is-disabled)')).backgroundColor === 'rgb(2, 128, 74)') // 等待按钮颜色过渡结束后检查悬停态。
    assert.equal(await page.getByRole('button', { name: '不可操作' }).isDisabled(), true) // 禁用按钮无法操作。
    const normal = page.getByPlaceholder('请输入示意文字') // 找到可输入控件。
    await normal.focus() // 使用浏览器焦点检查输入框轮廓。
    assert.equal(await normal.locator('xpath=..').evaluate((element) => getComputedStyle(element).outlineStyle), 'solid') // 聚焦时存在明确轮廓。
    await page.getByRole('button', { name: '选中', exact: true }).first().click() // 选择另一条状态行。
    assert.equal(await page.locator('.selected-row').count(), 1) // 只有一行处于选中态。
    assert.equal(await page.locator('.selected-row').getByRole('button', { name: '✓ 已选中' }).count(), 1) // 选中反馈不仅靠颜色。
    await page.getByRole('button', { name: '查看空态' }).click() // 切换真实表格的空态插槽。
    assert.equal(await page.getByText('暂无状态示例 ·').count(), 1) // 空态给出清晰说明。
    await page.getByRole('button', { name: '恢复示例' }).click() // 测试空态操作出口。
    assert.equal(await page.locator('.el-table__row').count(), 4) // 恢复后示意状态行重新出现。
    for (const width of [390, 320]) { // 检查普通手机和最窄手机尺寸。
      await page.setViewportSize({ width, height: 844 }) // 设置真实浏览器视口宽度。
      const layout = await page.evaluate(() => ({ viewport: innerWidth, page: document.documentElement.scrollWidth, table: document.querySelector('.el-table__body-wrapper').scrollWidth, tableWidth: document.querySelector('.el-table__body-wrapper').clientWidth })) // Element Plus 在内部表格滚动容器提供局部横向滚动。
      assert.ok(layout.page <= layout.viewport, `${width}px 时整页溢出：${JSON.stringify(layout)}`) // 页面不允许横向滚动。
      assert.ok(layout.table > layout.tableWidth, `${width}px 时表格未实现局部滚动：${JSON.stringify(layout)}`) // 只有表格容器允许局部横向滚动。
    } // 结束窄屏检查。
  } finally { // 失败和成功时都释放测试资源。
    await browser?.close() // 关闭浏览器进程。
    server.kill() // 结束临时预览服务。
  } // 结束清理。
}) // 结束浏览器验收测试。
