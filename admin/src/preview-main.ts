// 保留任务 00 的独立组件预览入口，避免正式登录覆盖既有验收页面。
import { createApp } from 'vue' // 只建立预览专用的 Vue 应用。
import { ElButton, ElInput, ElTag, ElTable, ElTableColumn } from 'element-plus' // 注册预览实际用到的组件。
import 'element-plus/theme-chalk/base.css' // 先加载组件基础样式。
import 'element-plus/theme-chalk/el-button.css' // 加载按钮样式。
import 'element-plus/theme-chalk/el-input.css' // 加载输入样式。
import 'element-plus/theme-chalk/el-tag.css' // 加载状态标签样式。
import 'element-plus/theme-chalk/el-table.css' // 加载表格样式。
import 'element-plus/theme-chalk/el-table-column.css' // 加载表格列样式。
import './styles/theme.css' // 最后应用项目主题覆盖。
import ThemePreview from './ThemePreview.vue' // 预览不加载认证与业务路由。
const app = createApp(ThemePreview) // 建立仅供组件检查的应用。
app.component('ElButton', ElButton) // 提供预览按钮。
app.component('ElInput', ElInput) // 提供预览输入框。
app.component('ElTag', ElTag) // 提供预览状态标签。
app.component('ElTable', ElTable) // 提供预览表格。
app.component('ElTableColumn', ElTableColumn) // 提供预览表格列。
app.mount('#app') // 渲染独立的主题验收页。
