<template>
  <div class="page-container">
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />
    <div v-else v-loading="loading">
    <!-- 统计卡（桌面一行 8 卡） -->
    <el-row :gutter="12" class="metric-row">
      <el-col v-for="m in data?.metrics || []" :key="m.label" :xs="12" :sm="6" :lg="3">
        <div class="metric-card" :class="{ 'metric-clickable': !!m.url }" @click="m.url && go(m.url)">
          <div class="metric-icon" :style="{ background: m.accent + '22', color: m.accent }">
            <el-icon :size="18"><component :is="m.icon" /></el-icon>
          </div>
          <div class="metric-body">
            <div class="metric-value">{{ m.value }}</div>
            <div class="metric-label">{{ m.label }}</div>
            <div class="metric-sub" :title="m.sub">{{ m.sub }}</div>
          </div>
          <el-icon v-if="m.url" class="metric-arrow" :size="13"><ArrowRight /></el-icon>
        </div>
      </el-col>
    </el-row>

    </div>
    <div class="workbench-layout" :class="{ 'without-field': !fieldUser.hasPerm('task:phase:record') }">
      <div class="field-slot" v-if="fieldUser.hasPerm('task:phase:record')">
        <FieldWorkbench @effort-loaded="personalEffort = $event" />
      </div>
        <div v-if="data" class="planned-tasks">
        <el-card shadow="never" class="section-card">
          <template #header>
            <div class="section-header">
              <span>我的待办 · 计划任务</span>
              <span class="section-count">{{ data?.my_tasks?.length || 0 }} 项</span>
            </div>
          </template>
          <div v-if="data?.my_tasks?.length" class="task-list equal-scroll">
            <div v-for="(t, i) in data.my_tasks" :key="i" class="task-item" @click="go(t.url)">
              <span class="task-type" :class="`task-type-${t.type_color}`">{{ t.type_label }}</span>
              <span class="task-title">{{ t.title }}</span>
              <span class="task-sub">{{ t.sub }}</span>
              <span class="task-time">{{ t.time }}</span>
            </div>
          </div>
          <el-empty v-else description="暂无待办任务" :image-size="60" />
        </el-card>

        </div>
      <aside v-if="data" class="workbench-sidebar" aria-label="提醒与快捷入口">
        <!-- 即将到期授权 -->
        <el-card v-if="data?.expiring_devices?.length" shadow="never" class="section-card reminder-card">
          <template #header>
            <div class="section-header"><span>30 天内到期授权</span></div>
          </template>
          <div v-for="d in data.expiring_devices" :key="d.id" class="license-expiry-item">
            <div class="license-customer" :title="d.customer_name">{{ d.customer_name }}</div>
            <div class="license-detail">
              <span class="expiring-name" :title="d.device_name">{{ d.device_name }}</span>
              <el-tag size="small" :type="d.remaining_days < 0 ? 'danger' : 'warning'">
                {{ d.remaining_days < 0 ? `已过期 ${-d.remaining_days} 天` : `剩 ${d.remaining_days} 天` }}
              </el-tag>
            </div>
          </div>
        </el-card>

      </aside>
      <!-- 即将到期客户（V28，仅客户管理者可见） -->
        <el-card v-if="data?.expiring_customers?.length" shadow="never" class="section-card reminder-card customer-reminder">
          <template #header>
            <div class="section-header"><span>即将到期客户</span></div>
          </template>
          <div v-for="c in data.expiring_customers" :key="c.id" class="expiring-item" @click="go('/app/customers')">
            <span class="expiring-name">{{ c.name }}</span>
            <span class="expiring-cust">{{ c.contract_end_date }}</span>
            <el-tag size="small" :type="(c.remaining_days ?? 0) < 0 ? 'danger' : 'warning'">
              {{ (c.remaining_days ?? 0) < 0 ? `已过期 ${-(c.remaining_days ?? 0)} 天` : `剩 ${c.remaining_days} 天` }}
            </el-tag>
          </div>
        </el-card>
      <el-card v-if="data" shadow="never" class="section-card shortcut-card">
          <template #header>
            <div class="section-header"><span>快捷入口</span></div>
          </template>
          <div class="quick-grid">
            <button type="button" v-for="q in (data?.quick_entries || []).slice(0, 3)" :key="q.url" class="quick-item" @click="go(q.url)">
              <div class="quick-title">{{ q.title }}</div>
            </button>
          </div>
        </el-card>
    </div>
    <div v-if="data">
    <!-- 最近巡检 + 设备类型分布（等高） -->
    <el-row :gutter="12" class="mt-3 equal-row">
      <el-col :xs="24" :md="14" class="equal-col">
        <el-card shadow="never" class="section-card">
          <template #header>
            <div class="section-header"><span>最近巡检</span></div>
          </template>
          <div v-if="data?.recent_inspections?.length" class="task-list equal-scroll">
            <div v-for="r in data.recent_inspections" :key="r.id" class="task-item" @click="go(`/app/inspections/${r.id}`)">
              <span class="task-type task-type-info">巡检</span>
              <span class="task-title">{{ r.title }}</span>
              <span class="task-sub">{{ r.customer_name }}</span>
              <el-tag size="small" :type="OVERALL_TAG[r.overall_status] || 'info'">{{ r.overall_status }}</el-tag>
            </div>
          </div>
          <el-empty v-else description="暂无巡检记录" :image-size="60" />
        </el-card>
      </el-col>
      <el-col :xs="24" :md="10" class="equal-col">
        <el-card shadow="never" class="section-card">
          <template #header>
            <div class="section-header"><span>设备类型分布</span></div>
          </template>
          <div v-if="hasDeviceData" ref="pieRef" class="type-pie" />
          <el-empty v-else description="暂无设备" :image-size="60" />
        </el-card>
      </el-col>
    </el-row>
    </div>
    <el-card v-if="personalEffort" shadow="never" class="section-card effort-overview">
      <template #header><div class="section-header"><span>{{ personalEffort.period }} 我的工时</span><el-button v-if="fieldUser.hasPerm('dashboard:reports')" link type="primary" @click="go('/app/worktime')">工时分析</el-button></div></template>
      <div class="effort-values"><span>跨任务去重投入：<strong>{{ personalEffort.person_days ?? '待记录' }}</strong> 人天</span><span>分任务累计：<strong>{{ personalEffort.task_person_days ?? '待记录' }}</strong> 人天</span></div>
      <details class="effort-details"><summary>统计口径与待核定记录</summary>
        <p>仅含已结束的同日实施，扣除工单挂起；不含路程及旧任务估算。</p>
        <p>未结束 {{ personalEffort.open_segments }} 段 · 跨日待核定 {{ personalEffort.pending_segments }} 段</p>
        <p v-if="personalEffort.overlap_seconds">跨任务重叠 {{ Math.round(personalEffort.overlap_seconds / 60) }} 分钟，已去重，需核对记录。</p>
      </details>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import FieldWorkbench, { type Effort } from '@/components/FieldWorkbench.vue'
import { useUserStore } from '@/stores/user'
const fieldUser = useUserStore()
import { ref, computed, onMounted, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight } from '@element-plus/icons-vue'
import * as echarts from 'echarts/core'
import { PieChart } from 'echarts/charts'
import { TooltipComponent, LegendComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import { fetchDashboard, type DashboardData } from '@/api/auth'
import { OVERALL_STATUS_TAG } from '@/utils/status'
import { useEcharts } from '@/utils/useEcharts'

echarts.use([PieChart, TooltipComponent, LegendComponent, SVGRenderer])

const OVERALL_TAG = OVERALL_STATUS_TAG
const router = useRouter()
const data = ref<DashboardData | null>(null)
const personalEffort = ref<Effort | null>(null)
const loading = ref(false)
const loadError = ref('')
const pieRef = ref<HTMLElement>()

// 设备类型分布：前 8 类 + 其余合并「其他」
const hasDeviceData = computed(() => {
  const stats = data.value?.device_type_stats || []
  return stats.some(([, cnt]) => (cnt || 0) > 0)
})

const pieData = computed(() => {
  const stats = (data.value?.device_type_stats || []).filter(([, cnt]) => (cnt || 0) > 0)
  if (!stats.length) return []
  const top = stats.slice(0, 8).map(([name, cnt]) => ({ name, value: cnt }))
  const rest = stats.slice(8).reduce((s, [, cnt]) => s + (cnt || 0), 0)
  if (rest > 0) top.push({ name: '其他', value: rest })
  return top
})

const pieOption = computed(() => ({
  tooltip: { trigger: 'item', formatter: '{b}：{c} 台（{d}%）' },
  legend: {
    orient: 'vertical',
    right: 4,
    top: 'middle',
    type: 'scroll',
    maxHeight: 180,
    textStyle: { fontSize: 12 },
  },
  series: [{
    type: 'pie',
    radius: ['42%', '70%'],
    center: ['36%', '50%'],
    avoidLabelOverlap: true,
    itemStyle: { borderRadius: 4, borderColor: 'var(--itsm-card-bg)', borderWidth: 1 },
    label: { show: false },
    data: pieData.value,
  }],
}))

// 自动处理初始化、resize、暗色重绘与销毁
const { render: renderPie } = useEcharts(pieRef, () => pieOption.value, {
  show: () => hasDeviceData.value,
})

onMounted(async () => {
  loading.value = true
  try {
    data.value = await fetchDashboard()
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '工作台加载失败，请刷新重试'
  } finally {
    loading.value = false
  }
  nextTick(renderPie)
})

const go = (url: string) => {
  if (url.startsWith('/app')) {
    router.push(url.replace('/app', ''))
  } else {
    window.location.href = url
  }
}
</script>

<style scoped>
.metric-row {
  margin-bottom: 12px;
}
.metric-card {
  display: flex;
  gap: 10px;
  align-items: center;
  background: var(--itsm-card-bg);
  border: 1px solid var(--itsm-border);
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 12px;
  min-width: 0;
}
.metric-clickable {
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s, transform 0.15s;
  position: relative;
}
.metric-clickable:hover {
  border-color: var(--itsm-primary);
  box-shadow: var(--itsm-shadow-sm);
  transform: translateY(-1px);
}
.metric-arrow {
  margin-left: auto;
  color: var(--itsm-text-muted);
  flex-shrink: 0;
  transition: transform 0.15s;
}
.metric-clickable:hover .metric-arrow {
  color: var(--itsm-primary);
  transform: translateX(2px);
}
.metric-icon {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.metric-body { min-width: 0; }
.metric-value {
  font-size: 18px;
  font-weight: 700;
  line-height: 1.2;
}
.metric-label {
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.metric-sub {
  font-size: var(--itsm-font-xs);
  color: var(--itsm-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
/* 等高行 */
.equal-row {
  display: flex;
}
.equal-col {
  display: flex;
  min-width: 0;
}
.section-card {
  margin-bottom: 12px;
  width: 100%;
  display: flex;
  flex-direction: column;
}
.section-card :deep(.el-card__body) {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}
.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 600;
  font-size: 14px;
}
.section-count {
  color: var(--itsm-text-muted);
  font-weight: 400;
  font-size: 12px;
}
.task-list {
  display: flex;
  flex-direction: column;
}
.task-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 4px;
  border-bottom: 1px dashed var(--itsm-border);
  cursor: pointer;
  font-size: 13px;
}
.task-item:hover {
  background: var(--el-fill-color-light);
}
.task-type {
  flex-shrink: 0;
  font-size: var(--itsm-font-xs);
  padding: 1px 6px;
  border-radius: 4px;
  color: var(--itsm-text-inverse);
}
.task-type-danger { background: var(--itsm-danger); }
.task-type-primary { background: var(--itsm-primary); }
.task-type-warning { background: var(--itsm-warning); }
.task-type-success { background: var(--itsm-success); }
.task-title {
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.task-sub {
  color: var(--itsm-text-muted);
  font-size: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}
.task-time {
  margin-left: auto;
  color: var(--itsm-text-muted);
  font-size: 12px;
  flex-shrink: 0;
}
.quick-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.quick-item {
  border: 1px solid var(--itsm-border);
  border-radius: 8px;
  padding: 10px 4px;
  background: transparent;
  color: inherit;
  font: inherit;
  min-height: 44px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.quick-item:hover {
  border-color: var(--itsm-primary);
}
.quick-title {
  font-size: 13px;
  font-weight: 500;
}
.quick-sub {
  font-size: var(--itsm-font-xs);
  color: var(--itsm-text-muted);
}
.license-expiry-item {
  min-width: 0;
  padding: 8px 0;
  font-size: 13px;
}
.license-customer {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--itsm-text-muted);
  margin-bottom: 4px;
}
.license-detail {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.license-detail .expiring-name { min-width: 0; }
.license-detail .el-tag { flex-shrink: 0; }
.expiring-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  font-size: 13px;
  cursor: pointer;
}
.expiring-item:hover {
  background: var(--el-fill-color-light);
}
.expiring-name {
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.expiring-cust {
  color: var(--itsm-text-muted);
  font-size: 12px;
  margin-right: auto;
}
.type-pie {
  height: 260px;
  width: 100%;
}
.workbench-layout { margin-bottom: 16px; display: grid; grid-template-columns: minmax(0, 1fr) minmax(300px, 28%); grid-template-areas: "field shortcuts" "planned reminders"; gap: 16px; align-items: stretch; }
.field-slot { grid-area: field; min-width: 0; display: flex; }
.field-slot :deep(.field-workbench) { flex: 1; min-width: 0; box-sizing: border-box; }
.planned-tasks { grid-area: planned; min-width: 0; display: flex; }
.workbench-sidebar { grid-area: reminders; min-width: 0; }
.shortcut-card { grid-area: shortcuts; min-width: 0; }
.workbench-layout.without-field { grid-template-areas: "planned shortcuts" ". reminders"; }
.workbench-layout :deep(.field-workbench), .workbench-layout .section-card { margin: 0; }
.workbench-sidebar { display: flex; }
.customer-reminder { grid-column: 2; }
.reminder-card :deep(.el-card__body) { max-height: 320px; overflow-y: auto; }
@media (max-width: 991px) {
  .workbench-layout { grid-template-columns: minmax(0, 1fr); grid-template-areas: "field" "planned" "shortcuts" "reminders"; }
  .workbench-layout.without-field { grid-template-areas: "planned" "shortcuts" "reminders"; }
  .customer-reminder { grid-column: 1; }
}
.equal-scroll { max-height: 300px; overflow-y: auto; }
.effort-values { display: flex; gap: 12px 32px; flex-wrap: wrap; }
.effort-details { margin-top: 8px; color: var(--itsm-text-muted); font-size: 13px; }
.effort-details summary { cursor: pointer; min-height: 44px; display: flex; align-items: center; }
@media (max-width: 767px) {
  .task-item { flex-wrap: wrap; min-height: 44px; }
  .task-title { white-space: normal; overflow-wrap: anywhere; flex: 1; }
  .task-sub { width: 100%; }
  .expiring-item { flex-wrap: wrap; }
  .quick-item { min-height: 44px; }
}
</style>
