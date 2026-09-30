<template>
  <div v-loading="loading" class="expand-detail">
    <template v-if="detail">
      <el-descriptions :column="cols" border size="small">
        <el-descriptions-item :label="label('overall_status', '总体状态')">
          <el-tag size="small" :type="OVERALL_STATUS_TAG[detail.overall_status] || 'info'">
            {{ detail.overall_status }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item :label="label('review_status', '审核状态')">
          <el-tag size="small" :type="REVIEW_STATUS_TAG[detail.review_status] || 'info'">
            {{ detail.review_status }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="审核人">{{ detail.reviewer_name || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('customer_name', '客户')">{{ detail.customer_name || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('task_title', '关联任务')">{{ detail.task_title || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('task_status', '任务状态')">{{ detail.task_status || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('task_contract_period', '合同时效')">
          {{ detail.task_contract_period || '-' }}
        </el-descriptions-item>
        <el-descriptions-item :label="label('task_deadline_period', '任务期限')">
          {{ detail.task_deadline_period || '-' }}
        </el-descriptions-item>
        <el-descriptions-item :label="label('task_actual_start', '实施开始')">{{ detail.task_actual_start || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('task_implementation_ended_at', '现场实施结束')">
          {{ detail.task_implementation_ended_at || '未记录' }}
        </el-descriptions-item>
        <el-descriptions-item :label="label('task_actual_end', '首次提交时间')">{{ detail.task_actual_end || '未提交' }}</el-descriptions-item>
        <el-descriptions-item :label="label('task_actual_duration', '实施耗时')">{{ detail.task_actual_duration || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('task_actual_effort', '实施人天')">
          {{ detail.task_actual_effort ?? '-' }}<span v-if="detail.task_actual_effort !== null"> 人天</span>
        </el-descriptions-item>
        <el-descriptions-item :label="label('inspection_date', '巡检日期')">{{ detail.inspection_date || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('inspector_name', '巡检人员')">{{ detail.inspector_name || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('submitted_report_name', '现场报告')">
          <el-link v-if="detail.submitted_report_name" type="primary" :underline="false"
            @click="downloadLatest">下载</el-link>
          <span v-else class="text-muted">无</span>
        </el-descriptions-item>
        <el-descriptions-item :label="label('report_file_name', '正式报告')">
          <el-link v-if="detail.report_file && detail.report_file_name" type="primary" :underline="false"
            @click="downloadFormal">下载</el-link>
          <span v-else class="text-muted">未生成</span>
        </el-descriptions-item>
        <el-descriptions-item :label="label('complete', '资料完整')">
          <el-tag size="small" :type="detail.complete ? 'success' : 'warning'">
            {{ detail.complete ? '完整' : '缺:' + (detail.missing_fields || []).join('、') }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item :label="label('location', '巡检地点')">{{ detail.location || '-' }}</el-descriptions-item>
        <el-descriptions-item :label="label('created_at', '创建时间')">{{ detail.created_at }}</el-descriptions-item>
      </el-descriptions>

      <div v-if="detail.task_segments" class="timing-bar-row">
        <TimingBar :segments="detail.task_segments" :status="detail.task_status"
          :actual-start="detail.task_actual_start" :actual-end="detail.task_actual_end" />
      </div>

      <el-divider content-position="left">结论</el-divider>
      <p class="detail-text">{{ detail.conclusion || '-' }}</p>

      <template v-if="detail.review_comment">
        <el-divider content-position="left">审核意见</el-divider>
        <p class="detail-text review-comment">{{ detail.review_comment }}</p>
      </template>

      <el-divider content-position="left">提交审核记录（每次上传 + 每轮审核）</el-divider>
      <VersionTimeline :versions="versions" entity-type="inspection" @deleted="load" />

      <el-divider content-position="left">操作</el-divider>
      <div class="action-bar">
        <el-button v-if="detail.task_id && user.hasPerm('inspection:edit') &&
          (detail.review_status === REVIEW_STATUS.PENDING ||
            detail.review_status === REVIEW_STATUS.APPROVED)"
          size="small" type="warning" plain @click="emit('supplement')">
          补传资料
        </el-button>
        <template v-if="detail.review_status === REVIEW_STATUS.DRAFT || detail.review_status === '草稿'">
          <el-button v-if="user.hasPerm('inspection:edit')" size="small" type="primary"
            @click="emit('submit')">提交审核</el-button>
        </template>
        <template v-else-if="detail.review_status === REVIEW_STATUS.PENDING">
          <el-button v-if="detail.can_review" size="small" type="success"
            @click="emit('review', true)">审核通过</el-button>
          <el-button v-if="detail.can_review" size="small" type="danger"
            @click="emit('review', false)">退回修改</el-button>
        </template>
        <el-button v-if="user.hasPerm('inspection:edit')" size="small" type="primary" plain
          @click="emit('edit')">编辑</el-button>
        <el-button v-if="user.hasPerm('inspection:delete')" size="small" type="danger" plain
          @click="emit('delete')">删除</el-button>
      </div>
      <NotificationHistory v-if="user.hasPerm('notify:view') && detail.task_id" entity-type="task" :entity-id="Number(detail.task_id)" />
    </template>
  </div>
</template>

<script setup lang="ts">
import NotificationHistory from '@/components/NotificationHistory.vue'
import TimingBar from '@/components/TimingBar.vue'
import { ref, watch, computed } from 'vue'
import { useMobile } from '@/utils/useMobile'
import VersionTimeline from '@/components/VersionTimeline.vue'
import { useUserStore } from '@/stores/user'
import {
  fetchInspection, fetchInspectionVersions,
  versionReportUrl, formalReportUrl,
  OVERALL_STATUS_TAG, REVIEW_STATUS_TAG, type Inspection, type SubmissionVersion,
} from '@/api/inspections'
import { entityFieldLabel, fetchEntityMeta, type EntityMeta } from '@/api/meta'
import { REVIEW_STATUS } from '@/utils/status'

const { isMobile } = useMobile()
// 移动端降为 2 列，避免每项过窄
const cols = computed(() => (isMobile.value ? 2 : 2))

const props = defineProps<{ row: Record<string, unknown> }>()
const emit = defineEmits<{
  (e: 'submit'): void
  (e: 'review', approved: boolean): void
  (e: 'supplement'): void
  (e: 'edit'): void
  (e: 'delete'): void
}>()

const user = useUserStore()
const loading = ref(false)
const detail = ref<Inspection | null>(null)
const versions = ref<SubmissionVersion[]>([])
const metadata = ref<EntityMeta>()
const label = (key: string, fallback: string) => entityFieldLabel(metadata.value, key, fallback)

async function load() {
  loading.value = true
  try {
    const [full, vers] = await Promise.all([
      fetchInspection(props.row.id as number),
      fetchInspectionVersions(props.row.id as number),
    ])
    detail.value = full
    versions.value = vers
  } catch { /* toast */ } finally {
    loading.value = false
  }
}

function downloadLatest() {
  const latest = versions.value.slice().reverse().find((v) => v.report_file)
  if (!latest || !detail.value) return
  window.open(versionReportUrl('inspection', latest.id), '_blank')
}

function downloadFormal() {
  if (!detail.value?.report_file_name) return
  window.open(formalReportUrl(detail.value.report_file_name), '_blank')
}

// 列表刷新后行对象被替换 → 自动重取详情保持新鲜
watch(() => props.row, () => { load() })

load()
fetchEntityMeta('inspection').then((meta) => { metadata.value = meta })
</script>

<style scoped>
.expand-detail { padding: 4px 8px 8px; }
.timing-bar-row { margin-top: 10px; }
.detail-text { white-space: pre-wrap; word-break: break-all; font-size: 13px; margin: 0; }
.review-comment { color: var(--el-color-danger); font-weight: 600; }
.action-bar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.text-muted { color: var(--itsm-text-muted); }
</style>
