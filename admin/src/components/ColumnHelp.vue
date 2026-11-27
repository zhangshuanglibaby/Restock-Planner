<script setup lang="ts"> // 列表字段的帮助按钮只解释口径，不改变筛选或计算。
import { ElPopover } from 'element-plus' // 点击弹出与导入页一致的说明面板。
import { Info } from '@lucide/vue' // 表头提示使用信息图标。
defineProps<{ title: string; description: string; note?: string }>() // 每列传入业务名称、定义及边界提示。
</script>
<template> <!-- 表头文案与帮助按钮分开，屏幕阅读器仍能找到列标题。 -->
  <ElPopover popper-class="workspace-help-popover" placement="top" :width="300" trigger="click"> <!-- 使用实际按钮触发，而非仅悬停。 -->
    <div class="workspace-help-content"><strong>{{ title }}</strong><p>{{ description }}</p><p v-if="note">{{ note }}</p></div> <!-- 展示该字段的计算口径或处理方式。 -->
    <template #reference><button type="button" class="workspace-help-button" :aria-label="`了解${title}`"><Info :size="14" aria-hidden="true" /></button></template> <!-- 图标四周只留约 2 像素，避免表头被撑宽。 -->
  </ElPopover> <!-- 结束帮助弹层。 -->
</template>
