// 第一步：只检查共享主题的固定契约，不依赖浏览器或后端数据。
import assert from 'node:assert/strict' // 断言让色阶或对比度回退立即失败。
import { readFileSync } from 'node:fs' // 读取真实 CSS 而不是复制一份测试色值作为实现。
import test from 'node:test' // 使用 Node 自带的轻量测试运行器。
const css = readFileSync(new URL('../src/styles/theme.css', import.meta.url), 'utf8') // 载入将被页面实际使用的主题文件。
const tokens = Object.fromEntries([...css.matchAll(/(--[\w-]+):\s*(#[\da-fA-F]{6}|var\(--[\w-]+\))/g)].map(([, name, value]) => [name, value])) // 收集 CSS 根变量的直接色值和引用。
const resolve = (name) => { // 将语义变量逐层解析到真实色值。
  const value = tokens[name] // 读取目标变量的声明。
  assert.ok(value, `缺少主题变量 ${name}`) // 找不到变量就直接报错。
  return value.startsWith('var(') ? resolve(value.slice(4, -1)) : value // 引用指向另一变量时递归解析。
} // 结束语义变量解析。
const brightness = (channel) => { // WCAG 使用线性化后的 sRGB 通道。
  const normalized = channel / 255 // 把 0–255 通道映射到 0–1。
  return normalized <= 0.04045 ? normalized / 12.92 : ((normalized + 0.055) / 1.055) ** 2.4 // 按 WCAG 公式线性化。
} // 结束通道计算。
const luminance = (hex) => { // 计算颜色的相对亮度。
  const [red, green, blue] = [1, 3, 5].map((index) => brightness(Number.parseInt(hex.slice(index, index + 2), 16))) // 将十六进制各通道转换成线性值。
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue // 按视觉权重计算亮度。
} // 结束亮度计算。
const contrast = (foreground, background) => { // 得到两种语义颜色的文字对比度。
  const values = [luminance(resolve(foreground)), luminance(resolve(background))].sort((a, b) => b - a) // 把较亮的颜色放在前面。
  return (values[0] + 0.05) / (values[1] + 0.05) // 返回 WCAG 对比度。
} // 结束对比度计算。
test('品牌 50–900 与参考色阶完全一致', () => { // 防止后续页面改动品牌基准色。
  const expected = ['#CFFEEA', '#B6FEDF', '#84FDC9', '#52FCB3', '#20FB9D', '#04E484', '#03B267', '#02804A', '#014E2D', '#001C10'] // 参考图是唯一测试基准。
  expected.forEach((value, index) => assert.equal(resolve(`--brand-${index === 0 ? 50 : index * 100}`), value)) // 单独检查 50 档，后续依次为 100–900 档。
}) // 结束色阶测试。
test('常规文字与背景对比度不低于 4.5:1', () => { // 所有普通大小可读文字均需达到 AA。
  const pairs = [ // 每组依次为前景文字和背景色。
    ['--text-primary', '--surface'], // 常规正文与卡片。
    ['--text-primary', '--page-bg'], // 正文与页面底色。
    ['--text-secondary', '--surface'], // 次要文字与卡片。
    ['--text-disabled', '--disabled-bg'], // 禁用文字与底色。
    ['--text-disabled', '--surface'], // 输入框占位文字。
    ['--brand-700', '--surface'], // 文字操作与白色表面。
    ['--action-text', '--action-bg'], // 主按钮默认深色字与品牌 600 绿。
    ['--action-hover-text', '--action-hover'], // 主按钮悬停白字与深绿色。
    ['--risk-text', '--risk-bg'], // 高风险标签。
    ['--warning-text', '--warning-bg'], // 需关注标签。
    ['--error-text', '--error-bg'], // 数据异常标签。
    ['--success-text', '--success-bg'], // 成功确认标签。
    ['--text-primary', '--surface-selected'], // 选中行正文。
    ['--text-primary', '--surface-hover'], // 悬停行正文。
  ] // 结束文字搭配清单。
  pairs.forEach(([foreground, background]) => assert.ok(contrast(foreground, background) >= 4.5, `${foreground} 与 ${background} 的对比度仅 ${contrast(foreground, background).toFixed(2)}:1`)) // 每一对都必须达标。
}) // 结束文字对比度测试。
test('主按钮使用品牌 600 并配可读的深色文字', () => { // 品牌绿作为全局主按钮默认背景。
  assert.equal(resolve('--action-bg'), resolve('--brand-600')) // 默认操作底色是 #03b267。
  assert.ok(contrast('--action-text', '--action-bg') >= 4.5) // 默认状态的小字仍清晰可读。
}) // 结束主按钮测试。
