<script setup lang="ts"> // 第一步：预览只维护组件状态，不伪造经营数据。
import { onMounted, ref } from 'vue' // 使用响应式状态演示交互与色值读取。
const levels = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900] // 色阶编号与参考图逐项对应。
const swatches = ref(levels.map((level) => ({ level, value: '' }))) // 色值将在浏览器中从 CSS 变量读取，避免重复维护。
onMounted(() => { // 页面挂载后才能读取已加载的主题变量。
  const styles = getComputedStyle(document.documentElement) // 从根节点获取真实生效的色值。
  swatches.value = levels.map((level) => ({ level, value: styles.getPropertyValue(`--brand-${level}`).trim() })) // 用真实主题值填入色阶说明。
}) // 结束浏览器色值读取。
const input = ref('') // 用户可亲自点击并输入以观察焦点状态。
const invalidInput = ref('') // 错误框保持独立示例，不提交数据。
const selected = ref('存在断货风险') // 默认选中一行以展示可识别的选中标记。
const showEmpty = ref(false) // 切换空表格，验证空态布局。
const rows = [ // 仅使用状态名称作为示意，不构造任何 SKU 或经营指标。
  { name: '存在断货风险', description: '独立红色标记', kind: 'risk', marker: '▲' }, // 危险状态通过文字与三角图形辨识。
  { name: '库存偏紧', description: '独立琥珀色标记', kind: 'warning', marker: '◆' }, // 关注状态通过文字与菱形辨识。
  { name: '数据异常', description: '独立紫色标记', kind: 'error', marker: '!' }, // 异常状态通过文字与感叹号辨识。
  { name: '已确认', description: '独立成功语义', kind: 'success', marker: '✓' }, // 确认状态不等于库存安全。
] // 结束纯视觉状态示例。
const rowClassName = ({ row }: { row: (typeof rows)[number] }) => row.name === selected.value ? 'selected-row' : '' // 当前行附加选中样式。
</script> <!-- 脚本仅服务于预览交互。 -->
<template> <!-- 第二步：按色阶、操作、表单、状态和列表分区核对。 -->
  <main class="preview"> <!-- 统一宽度容器避免整页横向滚动。 -->
    <header class="preview-header"> <!-- 说明当前预览的目标与边界。 -->
      <div class="eyebrow">THEME / 00</div> <!-- 标记本任务编号。 -->
      <h1>主题与组件状态预览</h1> <!-- 页面不承担正式业务导航。 -->
      <p class="muted">仅用于核查视觉与交互状态；以下表格为状态示意，不包含经营数据。</p> <!-- 避免误认样例为真实指标。 -->
    </header> <!-- 结束预览标题。 -->
    <section class="panel" aria-labelledby="colors-title"> <!-- 展示实际生效的品牌色阶。 -->
      <h2 id="colors-title">品牌色阶</h2> <!-- 色阶标题可被辅助技术引用。 -->
      <p class="muted">600 为 #03B267；白色小字主按钮使用对比度更高的 700 档。</p> <!-- 说明主色与按钮底色的区别。 -->
      <div class="swatches"> <!-- 自适应排版色阶。 -->
        <div v-for="swatch in swatches" :key="swatch.level" class="swatch"> <!-- 每个色阶独立卡片。 -->
          <div class="swatch-color" :style="{ '--swatch': `var(--brand-${swatch.level})` }" aria-hidden="true"></div> <!-- 色块只是视觉示意。 -->
          <span>{{ swatch.level }} · {{ swatch.value }}</span> <!-- 色值来自 CSS 根变量。 -->
        </div> <!-- 结束单个色阶卡片。 -->
      </div> <!-- 结束色阶展示。 -->
    </section> <!-- 结束色阶分区。 -->
    <section class="panel" aria-labelledby="buttons-title"> <!-- 展示按钮的基础与禁用状态。 -->
      <h2 id="buttons-title">操作与焦点</h2> <!-- 提醒可通过 Tab 观察焦点。 -->
      <p class="muted">按 Tab 查看焦点；鼠标悬停、按下时可查看按钮状态。</p> <!-- 提供操作方法。 -->
      <div class="stack"> <!-- 按钮可在窄屏换行。 -->
        <el-button type="primary">主要操作</el-button> <!-- 品牌 600 绿底搭配深色文字。 -->
        <el-button>次级操作</el-button> <!-- 次级按钮使用边框区分。 -->
        <el-button text>文字按钮</el-button> <!-- 深绿色文字满足阅读对比度。 -->
        <el-button type="primary" disabled>不可操作</el-button> <!-- 禁用状态采用中性色。 -->
      </div> <!-- 结束按钮列。 -->
    </section> <!-- 结束按钮分区。 -->
    <section class="panel" aria-labelledby="forms-title"> <!-- 展示表单的焦点、错误与禁用。 -->
      <h2 id="forms-title">输入与反馈</h2> <!-- 表单状态标题。 -->
      <div class="stack"> <!-- 多组表单在窄屏自动换行。 -->
        <label class="field">正常 / 点击查看焦点 <!-- 标签与输入建立关联。 -->
          <el-input v-model="input" placeholder="请输入示意文字" /> <!-- 焦点由输入框包裹层呈现。 -->
        </label> <!-- 结束普通输入框。 -->
        <label class="field">错误 / 可继续编辑 <!-- 错误状态保留输入能力。 -->
          <el-input v-model="invalidInput" class="has-error" aria-invalid="true" aria-describedby="input-error" placeholder="待核对内容" /> <!-- 错误边框和无障碍错误标志并用。 -->
          <span id="input-error" class="field-error" role="alert">! 输入内容需要核对</span> <!-- 错误文字与符号不依赖颜色。 -->
        </label> <!-- 结束错误输入框。 -->
        <label class="field">禁用 / 无法输入 <!-- 用标签明确不可编辑。 -->
          <el-input model-value="不可编辑" disabled /> <!-- 禁用输入框展示中性色。 -->
        </label> <!-- 结束禁用输入框。 -->
      </div> <!-- 结束表单列。 -->
    </section> <!-- 结束表单分区。 -->
    <section class="panel" aria-labelledby="status-title"> <!-- 区分风险、警告、异常和确认。 -->
      <h2 id="status-title">语义状态</h2> <!-- 每类状态有不同文案和图形。 -->
      <p class="muted">品牌绿色代表操作，不代表库存安全；以下状态同时使用文字和符号。</p> <!-- 说明色彩语义边界。 -->
      <div class="stack"> <!-- 状态标签在手机上自动换行。 -->
        <el-tag class="status-tag status-tag--risk">▲ 存在断货风险</el-tag> <!-- 红色断货风险。 -->
        <el-tag class="status-tag status-tag--warning">◆ 库存偏紧</el-tag> <!-- 琥珀色库存偏紧。 -->
        <el-tag class="status-tag status-tag--error">! 数据异常</el-tag> <!-- 紫色异常。 -->
        <el-tag class="status-tag status-tag--success">✓ 已确认</el-tag> <!-- 成功确认不代替业务安全判断。 -->
      </div> <!-- 结束状态标签。 -->
    </section> <!-- 结束语义分区。 -->
    <section class="panel" aria-labelledby="table-title"> <!-- 展示表格悬停、选中与空态。 -->
      <h2 id="table-title">列表与表格</h2> <!-- 列表状态标题。 -->
      <p class="muted">选中行有左侧线条和“已选中”文字；悬停任意行查看反馈。窄屏仅表格内部可滚动。</p> <!-- 解释非颜色标记。 -->
      <el-button @click="showEmpty = !showEmpty">{{ showEmpty ? '显示示例' : '查看空态' }}</el-button> <!-- 切换空态不请求后端。 -->
      <div class="table-wrap"> <!-- 水平滚动限制在表格区域。 -->
        <el-table :data="showEmpty ? [] : rows" :row-class-name="rowClassName" row-key="name" min-width="520" empty-text="暂无状态示例"> <!-- 使用真正的 Element Plus 表格。 -->
          <el-table-column prop="name" label="状态" min-width="140" /> <!-- 状态名称列。 -->
          <el-table-column label="标记" min-width="160"> <!-- 图形与文字共同表达状态。 -->
            <template #default="scope"> <!-- 读取当前行的示意状态。 -->
              <el-tag :class="`status-tag status-tag--${scope.row.kind}`">{{ scope.row.marker }} {{ scope.row.name }}</el-tag> <!-- 标签使用统一语义样式。 -->
            </template> <!-- 结束标记单元格。 -->
          </el-table-column> <!-- 结束标记列。 -->
          <el-table-column prop="description" label="说明" min-width="180" /> <!-- 说明为纯视觉文案。 -->
          <el-table-column label="选择" min-width="130"> <!-- 行操作按钮支持键盘选择。 -->
            <template #default="scope"> <!-- 取得行的名称。 -->
              <el-button text :aria-pressed="selected === scope.row.name" @click="selected = scope.row.name">{{ selected === scope.row.name ? '✓ 已选中' : '选中' }}</el-button> <!-- 选中态不单靠颜色提示。 -->
            </template> <!-- 结束选择单元格。 -->
          </el-table-column> <!-- 结束行操作列。 -->
          <template #empty> <!-- 无数据时显示下一步出口。 -->
            <div class="empty-table">暂无状态示例 · <el-button text @click="showEmpty = false">恢复示例</el-button></div> <!-- 空态可直接恢复。 -->
          </template> <!-- 结束空态插槽。 -->
        </el-table> <!-- 结束状态表格。 -->
      </div> <!-- 结束表格局部滚动区域。 -->
    </section> <!-- 结束列表分区。 -->
  </main> <!-- 结束预览容器。 -->
</template> <!-- 结束预览页面。 -->
