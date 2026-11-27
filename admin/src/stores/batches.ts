// 第一步：批次身份统一保存在内存中，服务端当前指针才是最终真相。
import { defineStore } from 'pinia' // 登录后各页面共享批次状态。
import { computed, ref } from 'vue' // 列表和当前值随服务端结果更新。
import { apiRequest } from '../api/client' // 读取历史和提交原子切换。
export interface ImportBatch { // 历史接口返回的批次及四类文件统计。
  id: number // 后端生成的批次编号。
  name: string // 批次名称用于页面上下文。
  as_of_date: string // 明确展示快照基准日。
  imported_at: string // 展示实际导入时间。
  sku_count: number // 不将样例记录数当成实时数据。
  record_counts: Record<string, number> // 按批次展示四类文件记录数。
  is_current: boolean // 服务端返回的当前标识。
  rule_version?: string // 该批次实际使用的计算规则版本。
  status?: string // 服务端批次状态，例如已导入。
} // 结束批次结构。
export const useBatchStore = defineStore('batches', () => { // 单一状态出口防止页面各自缓存旧指针。
  const items = ref<ImportBatch[]>([]) // 当前页读到的历史批次。
  const currentId = ref<number | null>(null) // 全局当前指针可为空。
  const revision = ref(0) // 成功切换才递增，驱动 SKU 和对话上下文失效。
  const current = computed(() => items.value.find((batch) => batch.id === currentId.value) ?? null) // 当前名称和基准日来自同一个批次。
  let switching = false // 同步锁先于网络调用，阻止重复点击发送两次。
  let generation = 0 // 每次服务端确认写入后作废此前启动的历史快照读取。
  let loading: { generation: number; promise: Promise<void> } | null = null // 只共用同一代的历史查询。
  function acceptCurrent(id: number): void { // 导入和切换成功后立即采用服务端确认的当前指针。
    generation += 1 // 旧 GET 即使晚到也不能把刚提交的批次覆盖回去。
    if (currentId.value !== id) revision.value += 1 // 跨批次时销毁旧详情和会话上下文。
    currentId.value = id // 列表名称随后由新一轮历史读取补齐。
  } // 结束服务端确认的指针更新。
  async function load(): Promise<void> { // 分页取完现行批次，旧版批次由后端排除。
    if (loading?.generation === generation) return loading.promise // 同一代并发请求才共享响应。
    const snapshot = generation // 把读取绑定到开始时的批次代际。
    const promise = (async () => { // 整轮分页作为一个不可中途覆盖的操作。
      const all: ImportBatch[] = [] // 等全部分页成功后再更新页面。
      let page = 1 // 后端分页从一开始。
      let pointer: number | null = null // 当前指针随每页结果返回。
      while (true) { // 直到最后一页不足一百条。
        const result = await apiRequest<{ items: ImportBatch[]; current_batch_id: number | null }>(`/api/import-batches?page=${page}&page_size=100`) // 接口限制每页最多一百条。
        all.push(...result.items) // 累积全部历史快照供人工切换。
        pointer = result.current_batch_id // 当前批次仍以服务器返回为准。
        if (result.items.length < 100) break // 不再请求空白尾页。
        page += 1 // 历史超过一百批时继续查询。
      } // 结束分页遍历。
      if (snapshot !== generation) return // 写入期间启动的旧 GET 不再有资格更新全局状态。
      items.value = all // 全部成功后原子更新已加载的历史。
      if (currentId.value !== pointer) revision.value += 1 // 外部或其他页面切换也让旧上下文失效。
      currentId.value = pointer // 空库保留 null，不造假批次。
    })() // 实际读取与复用标记分开，旧请求不能释放新请求。
    loading = { generation: snapshot, promise } // 同代页面共用这一次完整分页读取。
    try { await promise } finally { if (loading?.promise === promise) loading = null } // 只清理自己的在途请求。
  } // 结束批次恢复。
  async function switchTo(id: number): Promise<void> { // 只有服务端成功才更换本地当前值。
    if (switching || id === currentId.value) return // 相同目标和重复点击不发请求。
    switching = true // 在第一个 await 前锁定操作。
    try { // 失败保留原批次和缓存版本。
      const result = await apiRequest<{ current_batch_id: number }>('/api/import-batches/current', { method: 'PUT', body: JSON.stringify({ batch_id: id }) }) // 原子更新服务端指针。
      acceptCurrent(result.current_batch_id) // 服务端确认后更新指针并作废切换前的 GET。
      void load().catch(() => { /* 指针已切换成功；历史列表失败由页面刷新入口重试。 */ }) // 新一代历史读取补齐名称，不回滚成功切换。
    } finally { // 超时或错误后仍允许重试。
      switching = false // 释放重复提交锁。
    } // 结束切换保护。
  } // 结束切换。
  function clear(): void { // 退出时不把之前账号的批次留在内存里。
    generation += 1 // 注销后禁止旧账号的历史请求重新填充全局状态。
    items.value = [] // 清除历史批次。
    currentId.value = null // 清除当前指针。
    revision.value += 1 // 强制销毁旧业务上下文。
  } // 结束清理。
  return { items, currentId, current, revision, load, acceptCurrent, switchTo, clear } // 页面通过同一状态读取和切换。
}) // 结束批次 store。
