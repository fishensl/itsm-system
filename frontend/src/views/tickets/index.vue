<template>
  <div class="page-container">
    <template v-if="!materialsOnly">
    <div class="page-header">
      <h2 class="page-title">工单管理</h2>
      <div class="header-actions">
        <el-button :icon="Download" plain @click="doExport('excel')">导出记录</el-button>
        <el-button :icon="FolderOpened" plain @click="doExport('zip')">导出报告包</el-button>
        <el-button v-if="user.hasPerm('ticket:add')" type="primary" :icon="Plus" @click="openCreate">
          新建工单
        </el-button>
      </div>
    </div>

    <!-- V24 导出筛选 -->
    <ExportDialog v-model="excelExportVisible" module="ticket" title="导出工单"
      @submit="onExcelSubmit" />
    <ExportDialog v-model="bundleExportVisible" module="ticket" mode="bundle"
      title="导出工单报告包" @submit="onBundleSubmit" />

    <!-- 筛选 -->
    <MobileFilterPanel :filters="{ search: query.search, status: query.status, priority: query.priority, customer: query.customer_id, mine: query.scope === 'mine', dates: dateRange, incomplete: incompleteOnly }">
    <el-card shadow="never" class="filter-card">
      <div class="filter-row">
        <el-input v-model="query.search" placeholder="搜索标题 / 单号" clearable class="filter-search"
          @keyup.enter="reload" @clear="reload" />
        <el-select v-model="query.status" placeholder="状态" clearable class="filter-item" @change="reload">
          <el-option v-for="s in dicts?.statuses || []" :key="s" :label="s" :value="s" />
        </el-select>
        <el-select v-model="query.priority" placeholder="优先级" clearable class="filter-item" @change="reload">
          <el-option v-for="p in dicts?.priorities || []" :key="p" :label="p" :value="p" />
        </el-select>
        <el-select v-model="query.customer_id" placeholder="客户" clearable filterable class="filter-item" @change="reload">
          <el-option v-for="c in dicts?.customers || []" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-date-picker v-model="dateRange" type="daterange" value-format="YYYY-MM-DD" start-placeholder="开始日期"
          end-placeholder="结束日期" class="filter-item date-range" @change="onDateChange" />
        <el-checkbox v-model="query.scope" true-label="mine" false-label="all" @change="reload">
          只看我的
        </el-checkbox>
        <el-checkbox v-model="incompleteOnly" @change="reload">仅看不完整</el-checkbox>
        <el-button type="primary" plain :icon="Search" @click="reload">查询</el-button>
      </div>
    </el-card>
    </MobileFilterPanel>

    <!-- 列表（点击行内展开详情） -->
    <DataTable
      ref="tableRef"
      :columns="columns"
      :fetch-data="fetchTickets"
      :query="query"
      row-key="id"
      expandable
      :column-settings="{ storageKey: 'cols_tickets' }"
    >
      <template #expand="{ row }">
        <TicketExpandRow
          :row="row"
          @action="(a: string, assigneeVal?: string, approved?: boolean) => doAction(row as unknown as Ticket, a, assigneeVal, approved)"
          @audit="(approved: boolean) => openAudit(row as unknown as Ticket, approved)"
          @submit="openSubmit(row as unknown as Ticket)"
          @suspend="openSuspend(row as unknown as Ticket)"
          @progress="openProgress(row as unknown as Ticket)"
          @contract-review="(approved: boolean) => doAction(row as unknown as Ticket, 'contract_review', undefined, approved)"
          @edit="openEdit(row as unknown as Ticket)"
          @archive="onArchive(row as unknown as Ticket)"
          @delete="onDelete(row as unknown as Ticket)"
        />
      </template>
    </DataTable>
    </template>

    <!-- 派单弹窗（选择处理人） -->
    <el-dialog v-model="assignVisible" :title="assignTarget ? `派单：${assignTarget.number}` : '派单'"
      width="440px" destroy-on-close>
      <el-form label-width="80px">
        <el-form-item label="处理人">
          <el-select v-model="assignUserId" filterable placeholder="选择处理人" class="w-full">
            <el-option v-for="u in assignUsers" :key="u.id" :label="u.name" :value="u.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="前往时间">
          <el-date-picker v-model="assignVisitAt" type="datetime"
            value-format="YYYY-MM-DDTHH:mm" format="YYYY-MM-DD HH:mm"
            placeholder="选择计划前往时间" class="w-full" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="assignVisible = false">取消</el-button>
        <el-button type="primary" :loading="assigning" @click="doAssign">确认派单</el-button>
      </template>
    </el-dialog>

    <!-- 挂起工单（采购等待/无法处置暂停处置时效） -->
    <el-dialog v-model="suspendVisible" title="挂起工单" width="480px" destroy-on-close>
      <el-alert type="info" :closable="false" class="mb-2"
        title="挂起期间不计处置时效（SLA 自动顺延）；恢复后需继续处置或提交审核。" />
      <el-form label-width="80px">
        <el-form-item label="挂起原因" required>
          <el-input v-model="suspendReason" type="textarea" :rows="3"
            placeholder="如：18日提交采购申请，等待备件到货（23日到货）" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="suspendVisible = false">取消</el-button>
        <el-button type="warning" :loading="suspending" @click="doSuspend">确认挂起</el-button>
      </template>
    </el-dialog>

    <!-- 处置进展（现场拍照 + 文字说明） -->
    <el-dialog v-model="progressVisible" title="添加处置进展" width="520px" destroy-on-close>
      <el-form label-width="90px">
        <el-form-item label="进展说明">
          <el-input v-model="progressContent" type="textarea" :rows="4"
            placeholder="按规范填写处置进展，如：9:10 远程排查确认为设备故障 → 提交采购申请挂起 → 23日备件到货上门安装" />
        </el-form-item>
        <el-form-item label="现场照片">
          <el-upload ref="progressUploadRef" list-type="picture-card" :auto-upload="false" multiple
            accept=".png,.jpg,.jpeg,.gif,.bmp,.webp"
            :on-change="onProgressPhotosChange" :on-remove="onProgressPhotoRemove" class="photo-upload">
            <el-icon><Plus /></el-icon>
          </el-upload>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="progressVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingProgress" @click="doProgress">保存进展</el-button>
      </template>
    </el-dialog>

    <!-- 提交审核（报告可选 + 诊断/方案 + 提交备注） -->
    <el-dialog v-model="submitVisible" title="提交审核" width="min(560px, 96vw)" destroy-on-close>
      <el-form label-width="90px">
        <el-form-item label="故障报告（可选）">
          <el-upload ref="submitUploadRef" drag :auto-upload="false" :limit="1"
            accept=".docx,.pdf,.xlsx,.png,.jpg,.jpeg,.gif,.bmp,.webp,.zip"
            :on-change="onSubmitFileChange" :on-remove="() => submitFile = null">
            <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
            <div class="el-upload__text">已有故障报告可在此上传；没有报告也可直接提交审核</div>
          </el-upload>
        </el-form-item>
        <el-form-item label="诊断分析">
          <el-input v-model="submitForm.diagnosis" type="textarea" :rows="2" placeholder="故障诊断（可选）" />
        </el-form-item>
        <el-form-item label="解决方案">
          <el-input v-model="submitForm.solution" type="textarea" :rows="3" placeholder="处置方案（可选）" />
        </el-form-item>
        <el-form-item label="提交备注">
          <el-input v-model="submitForm.note" type="textarea" :rows="2"
            placeholder="不便写入报告的实际情况（可选），将随本次提交留档" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="submitVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="doSubmit">提交审核</el-button>
      </template>
    </el-dialog>

    <!-- 审核弹窗（退回修改：原因 + 修改要求） -->
    <el-dialog v-model="auditVisible" :title="auditApproved ? '审核通过' : '退回修改'" width="520px"
      destroy-on-close>
      <el-form label-width="90px">
        <template v-if="auditApproved">
          <el-form-item label="审核意见">
            <el-input v-model="auditRemark" type="textarea" :rows="3" placeholder="审核意见（可选）" />
          </el-form-item>
        </template>
        <template v-else>
          <el-form-item label="退回原因" required>
            <el-input v-model="auditRemark" type="textarea" :rows="2"
              placeholder="如：缺少变更记录、处理方案不完整" />
          </el-form-item>
          <el-form-item label="需要修改" required>
            <el-input v-model="auditRequirements" type="textarea" :rows="3"
              placeholder="填写需要修改的内容，工程师将按此要求修改后重新提交审核" />
          </el-form-item>
        </template>
      </el-form>
      <template #footer>
        <el-button @click="auditVisible = false">取消</el-button>
        <el-button type="primary" :loading="auditing" @click="doAudit">
          {{ auditApproved ? '审核通过' : '退回修改' }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 新建/编辑工单 -->
    <el-dialog v-model="formVisible" :title="form.id ? '编辑工单' : '新建工单'" width="640px" top="5vh" destroy-on-close>
      <el-form ref="formRef" :model="form" :rules="formRules" label-width="100px">
        <el-form-item label="标题" prop="title">
          <el-input v-model="form.title" placeholder="必填，如：核心交换机宕机" />
        </el-form-item>
        <el-row :gutter="12">
          <el-col :xs="24" :sm="12">
            <el-form-item label="客户">
              <el-select v-model="form.customer_id" filterable clearable class="w-full">
                <el-option v-for="c in regionCustomers" :key="c.id" :label="c.name" :value="c.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="客户名称">
              <el-input v-model="form.customer_name" placeholder="外网或未关联客户时手填" />
            </el-form-item>
          </el-col>
          <el-col :xs="24">
            <el-form-item v-if="selectedCustomerExpired" label="合同过期" class="mb-0">
              <el-alert type="warning" :closable="false" show-icon class="w-full"
                :title="`该客户合同已过期（${selectedCustomerEnd}）。需填写例外原因，提交后由部门主管审核放行。`" />
            </el-form-item>
          </el-col>
          <el-col v-if="selectedCustomerExpired" :xs="24">
            <el-form-item label="例外原因" required>
              <el-input v-model="form.contract_exception_reason" type="textarea" :rows="2"
                placeholder="如：紧急抢修，客户承诺续签，特批安排" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="优先级">
              <el-select v-model="form.priority" class="w-full">
                <el-option v-for="p in dicts?.priorities || []" :key="p" :label="p" :value="p" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="严重级别">
              <el-select v-model="form.severity_level" clearable class="w-full" placeholder="P1-紧急/P2-高/P3-中/P4-低">
                <el-option v-for="s in dicts?.severity_levels || []" :key="s" :label="s" :value="s" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="来源">
              <el-select v-model="form.source_type" class="w-full">
                <el-option v-for="s in TICKET_SOURCE_TYPES" :key="s" :label="s" :value="s" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="报修联系人">
              <el-input v-model="form.reporter" placeholder="姓名" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="联系电话">
              <el-input v-model="form.reporter_phone" placeholder="手机号或座机" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="故障时间">
              <el-date-picker v-model="form.reported_at" type="datetime"
                value-format="YYYY-MM-DDTHH:mm" format="YYYY-MM-DD HH:mm"
                placeholder="选择故障发生时间" class="w-full" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="故障地点">
              <el-input v-model="form.fault_location" placeholder="如：西区机房" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="故障分类" prop="category_path">
              <el-cascader
                v-model="form.category_path"
                :options="cascadeOptions"
                :props="{ emitPath: true, checkStrictly: false, value: 'value', label: 'label', children: 'children' }"
                :show-all-levels="true"
                filterable
                clearable
                placeholder="请选择完整的一级 → 二级 → 三级"
                class="w-full"
              />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item label="关联设备">
              <el-select v-model="form.related_device_id" filterable clearable class="w-full"
                placeholder="按客户过滤，可搜索">
                <el-option v-for="d in filteredDevices" :key="d.id" :label="d.device_name" :value="d.id" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="处置方式">
          <el-radio-group v-model="form.dispatch_mode">
            <el-radio value="pending">待派单（调度分配）</el-radio>
            <el-radio value="self_accept">我自己接单处置</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">{{ form.id ? '保存' : '创建' }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import MobileFilterPanel from '@/components/MobileFilterPanel.vue'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import type { UploadFile } from 'element-plus/es/components/upload'
import { ref, reactive, computed, onMounted } from 'vue'
import { Plus, Search, Download, FolderOpened, UploadFilled } from '@element-plus/icons-vue'
import DataTable, { type DataColumn } from '@/components/DataTable.vue'
import TicketExpandRow from './TicketExpandRow.vue'
import { useUserStore } from '@/stores/user'
import { useUiStore } from '@/stores/ui'
import {
  fetchTickets, fetchTicket, createTicket, updateTicket, deleteTicket, ticketAction,
  ticketActionSubmit, ticketAddProgress, fetchTicketVersions, fetchTicketDicts,
  TICKET_STATUS_TAG, archiveTicketAsCase,
  exportTickets, exportTicketBundle,
  type Ticket, type TicketDicts,
} from '@/api/tickets'
import ExportDialog from '@/components/ExportDialog.vue'
import { handleExportResult } from '@/utils/export'
import { TICKET_PRIORITY_TAG, TICKET_SOURCE_TYPES } from '@/utils/status'
import type { SubmissionVersion as SV } from '@/api/inspections'
import { fetchDepartments } from '@/api/system'
import type { FaultCategoryNode } from '@/api/faults'
import { fetchEntityMeta, mergeFieldMeta, type EntityFieldMeta } from '@/api/meta'

const user = useUserStore()
const ui = useUiStore()
const dicts = ref<TicketDicts | null>(null)
const listFieldMeta = ref<EntityFieldMeta[]>([])

/** 关联设备下拉：按所选客户过滤（未选客户时展示全部） */
const filteredDevices = computed(() => {
  const list = dicts.value?.devices || []
  if (!form.customer_id) return list
  return list.filter((d) => d.customer_id === form.customer_id)
})

/** 客户下拉：优先按直接关联客户过滤；无直接关联时按负责区域过滤；再兜底全部 */
const regionCustomers = computed(() => {
  const custs = dicts.value?.customers || []
  const cids = user.user?.customer_ids || []
  if (cids.length) return custs.filter((c) => cids.includes(c.id))
  const rids = user.user?.region_ids || []
  if (!rids.length) return custs
  const filtered = custs.filter((c) => c.region_id !== null && rids.includes(c.region_id))
  return filtered.length ? filtered : custs
})

/** 当前所选客户是否合同过期（选中后提示例外流程） */
const selectedCustomerExpired = computed(() => {
  const c = regionCustomers.value.find((x) => x.id === form.customer_id)
  return c?.contract_status === '已过期'
})
const selectedCustomerEnd = computed(() => {
  const c = regionCustomers.value.find((x) => x.id === form.customer_id)
  return c?.contract_end_date || ''
})

const query = reactive<Record<string, unknown>>({ search: '', status: '', priority: '', customer_id: undefined, scope: 'all' })
const dateRange = ref<[string, string] | null>(null)
const incompleteOnly = ref(false)
const tableRef = ref()

const columns = computed<DataColumn[]>(() => mergeFieldMeta([
  { key: 'title', label: '标题', minWidth: 180, asTitle: true },
  { key: 'number', label: '单号', width: 130 },
  { key: 'status', label: '状态', width: 90, type: 'tag', asTag: true, tagMap: TICKET_STATUS_TAG },
  { key: 'priority', label: '优先级', width: 80, type: 'tag', tagMap: TICKET_PRIORITY_TAG },
  { key: 'severity_level', label: '严重级别', width: 100, defaultVisible: false },
  { key: 'customer_name', label: '客户', minWidth: 100 },
  { key: 'reporter', label: '报修人', width: 100, defaultVisible: false },
  { key: 'fault_category', label: '故障分类', minWidth: 150, defaultVisible: false,
    render: (r) => r.fault_category || '-' },
  { key: 'assigned_to', label: '处理人', width: 90 },
  { key: 'handling_duration', label: '处置时效', width: 120,
    render: (r) => `${r.handling_duration || '-'}${r.timing?.active ? '（截至当前）' : ''}` },
  { key: 'complete', label: '资料完整', width: 100, type: 'tag',
    tagMap: { true: 'success', false: 'warning' } as Record<string, 'success' | 'warning'>,
    valueMap: { true: '完整', false: '不完整' } },
  { key: 'created_at', label: '创建时间', width: 130 },
  { key: 'actions', label: '操作', width: 150, type: 'action', fixed: 'right',
    actions: [
      { label: '派单', type: 'primary', link: true, icon: 'UserFilled',
        disabled: (row) => !canAssign.value || row.status !== '待派单',
        onClick: (row) => openAssignDialog(row as unknown as Ticket) },
      { label: '处理', type: 'primary', link: true, perm: 'ticket:view', icon: 'View',
        onClick: (row) => tableRef.value?.toggleExpand(row) },
      { label: '删除', type: 'danger', link: true, perm: 'ticket:delete', icon: 'Delete',
        onClick: (row) => onDelete(row as unknown as Ticket) },
    ] },
], listFieldMeta.value))

// 当前操作目标工单 + 详情数据（审核/提交弹窗共用）
const actionRow = ref<Ticket | null>(null)
const detail = ref<Ticket | null>(null)
const versions = ref<SV[]>([])

async function loadTarget(row: Ticket) {
  const [full, vers] = await Promise.all([
    fetchTicket(row.id),
    fetchTicketVersions(row.id),
  ])
  detail.value = full
  versions.value = vers
}

async function doAction(row: Ticket, action: string, assigneeVal?: string, approved?: boolean) {
  actionRow.value = row
  const payload: { action: string; assignee?: string; approved?: boolean } = { action }
  if (action === 'assign') {
    if (!assigneeVal?.trim()) { ui.toast('请选择处理人', 'warning'); return }
    payload.assignee = assigneeVal.trim()
  }
  if (typeof approved === 'boolean') payload.approved = approved
  try {
    await ticketAction(row.id, payload)
    ui.toast('操作成功', 'success')
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  }
}

// ---- 派单（ticket:assign 或部门主管，admin 短路） ----
const canAssign = computed(() =>
  user.hasPerm('ticket:assign') || user.isSupervisor)

const assignVisible = ref(false)
const assigning = ref(false)
const assignTarget = ref<Ticket | null>(null)
const assignUserId = ref<number | null>(null)
const assignVisitAt = ref('')
const assignUsers = ref<{ id: number; name: string }[]>([])

async function openAssignDialog(row: Ticket) {
  assignTarget.value = row
  assignUserId.value = null
  assignVisitAt.value = currentDateTime()
  if (!assignUsers.value.length) {
    try {
      const d = await fetchDepartments()
      assignUsers.value = d.users
    } catch { /* toast */ }
  }
  assignVisible.value = true
}

async function doAssign() {
  if (!assignTarget.value || !assignUserId.value) {
    ui.toast('请选择处理人', 'warning')
    return
  }
  const name = assignUsers.value.find((u) => u.id === assignUserId.value)?.name || ''
  if (!name) return
  assignVisible.value = false
  actionRow.value = assignTarget.value
  assigning.value = true
  try {
    await ticketAction(assignTarget.value.id, {
      action: 'assign', assignee: name, visit_at: assignVisitAt.value || undefined,
    })
    ui.toast(`已派发给 ${name}`, 'success')
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    assigning.value = false
  }
}

async function openAudit(row: Ticket, approved: boolean) {
  actionRow.value = row
  try {
    await loadTarget(row)
  } catch {
    ui.toast('加载详情失败', 'error')
    return
  }
  auditApproved.value = approved
  auditRemark.value = ''
  auditRequirements.value = ''
  auditVisible.value = true
}

async function doAudit() {
  if (!detail.value) return
  if (!auditApproved.value) {
    if (!auditRemark.value.trim()) {
      ui.toast('请填写退回原因', 'warning')
      return
    }
    if (!auditRequirements.value.trim()) {
      ui.toast('请填写需要修改的内容（修改要求）', 'warning')
      return
    }
  }
  auditing.value = true
  try {
    await ticketAction(detail.value.id, {
      action: 'audit',
      approved: auditApproved.value,
      remark: auditRemark.value.trim(),
      requirements: auditRequirements.value.trim(),
    })
    ui.toast(`${auditApproved.value ? '审核通过' : '退回修改'}成功`, 'success')
    auditVisible.value = false
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    auditing.value = false
  }
}

// 提交审核（故障报告可选 + 诊断/方案 + 提交备注）
const props = withDefaults(defineProps<{ materialsOnly?: boolean }>(), { materialsOnly: false })
const emit = defineEmits<{ (e: 'materials-saved'): void }>()
defineExpose({ openMaterials })
async function openMaterials(id: number) { await openSubmit({ id } as Ticket) }
const submitVisible = ref(false)
const submitting = ref(false)
const submitUploadRef = ref()
const submitFile = ref<File | null>(null)
const submitForm = reactive({ diagnosis: '', solution: '', note: '' })

// 审核弹窗
const auditVisible = ref(false)
const auditApproved = ref(true)
const auditRemark = ref('')
const auditRequirements = ref('')
const auditing = ref(false)

async function openSubmit(row: Ticket) {
  actionRow.value = row
  try {
    await loadTarget(row)
  } catch {
    ui.toast('加载详情失败', 'error')
    return
  }
  submitFile.value = null
  submitForm.diagnosis = ''
  submitForm.solution = ''
  submitForm.note = ''
  submitUploadRef.value?.clearFiles?.()
  submitVisible.value = true
}

function onSubmitFileChange(f: UploadFile) {
  submitFile.value = f.raw ?? null
}

async function doSubmit() {
  if (!detail.value) return
  submitting.value = true
  try {
    const fd = new FormData()
    fd.append('action', 'submit')
    if (submitFile.value) fd.append('report_file', submitFile.value)
    fd.append('diagnosis', submitForm.diagnosis)
    fd.append('solution', submitForm.solution)
    fd.append('note', submitForm.note)
    await ticketActionSubmit(detail.value.id, fd)
    ui.toast('已提交审核（生成提交记录）', 'success')
    submitVisible.value = false
    emit('materials-saved')
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    submitting.value = false
  }
}

async function onDelete(t: Ticket) {
  try {
    await ElMessageBox.confirm(`确定删除工单「${t.number}」吗？`, '删除确认', { type: 'warning' })
  } catch { return }
  try {
    await deleteTicket(t.id)
    ui.toast('已删除', 'success')
    if (detail.value?.id === t.id) detail.value = null
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  }
}

// ==================== 挂起（V28：采购等待/无法处置暂停处置时效） ====================
const suspendVisible = ref(false)
const suspending = ref(false)
const suspendReason = ref('')
const suspendRow = ref<Ticket | null>(null)

function openSuspend(row: Ticket) {
  suspendRow.value = row
  suspendReason.value = ''
  suspendVisible.value = true
}

async function doSuspend() {
  if (!suspendReason.value.trim()) {
    ui.toast('请填写挂起原因', 'warning')
    return
  }
  suspending.value = true
  try {
    await ticketAction(suspendRow.value!.id, { action: 'suspend', remark: suspendReason.value.trim() })
    ui.toast('工单已挂起（处置时效暂停）', 'success')
    suspendVisible.value = false
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    suspending.value = false
  }
}

// ==================== 处置进展（V28：文字 + 现场照片） ====================
const progressVisible = ref(false)
const savingProgress = ref(false)
const progressRow = ref<Ticket | null>(null)
const progressContent = ref('')
const progressUploadRef = ref()
const progressPhotos = ref<File[]>([])

function openProgress(row: Ticket) {
  progressRow.value = row
  progressContent.value = ''
  progressPhotos.value = []
  progressUploadRef.value?.clearFiles?.()
  progressVisible.value = true
}

function onProgressPhotosChange(f: UploadFile) {
  if (f.raw) progressPhotos.value.push(f.raw)
}

function onProgressPhotoRemove(f: UploadFile) {
  const idx = progressPhotos.value.indexOf(f.raw as File)
  if (idx >= 0) progressPhotos.value.splice(idx, 1)
}

async function doProgress() {
  if (!progressContent.value.trim() && !progressPhotos.value.length) {
    ui.toast('请填写进展说明或上传现场照片', 'warning')
    return
  }
  savingProgress.value = true
  try {
    const fd = new FormData()
    fd.append('action', 'add_progress')
    fd.append('content', progressContent.value.trim())
    progressPhotos.value.forEach((p) => fd.append('photos', p))
    await ticketAddProgress(progressRow.value!.id, fd)
    ui.toast('处置进展已记录', 'success')
    progressVisible.value = false
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    savingProgress.value = false
  }
}

// 新建
const formVisible = ref(false)
const saving = ref(false)
const formRef = ref()
const form = reactive<Record<string, unknown>>({
  id: null, title: '', customer_id: null, customer_name: '', priority: '中', source_type: '手动创建',
  category_path: [], severity_level: '', related_device_id: null, description: '', dispatch_mode: 'pending',
  reporter: '', reporter_phone: '', reported_at: '', fault_location: '', visit_at: '',
  contract_exception_reason: '',
})

function currentDateTime() {
  const now = new Date()
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60_000)
  return local.toISOString().slice(0, 16)
}
function isCompleteCategoryPath(value: unknown): value is string[] {
  if (!Array.isArray(value) || value.length !== 3 || value.some((item) => !String(item || '').trim())) {
    return false
  }
  let nodes = dicts.value?.fault_types || []
  for (const name of value) {
    const node = nodes.find((item) => item.name === name)
    if (!node) return false
    nodes = node.children || []
  }
  return nodes.length === 0
}

const formRules = {
  title: [{ required: true, message: '请输入工单标题', trigger: 'blur' }],
  category_path: [{
    validator: (_rule: unknown, value: unknown, callback: (error?: Error) => void) => {
      if (isCompleteCategoryPath(value)) callback()
      else callback(new Error('请选择完整的一级、二级、三级故障分类'))
    },
    trigger: 'change',
  }],
}

/** el-cascader 选项：三级树转 {value,name,children}（选一级→二级→三级逐级展开） */
const cascadeOptions = computed(() => {
  const convert = (nodes: FaultCategoryNode[]): unknown[] =>
    nodes.map((n) => ({ value: n.name, label: n.name,
      children: n.children?.length ? convert(n.children) : undefined }))
  return convert(dicts.value?.fault_types || [])
})

function openCreate() {
  Object.assign(form, { id: null, title: '', customer_id: null, customer_name: '', priority: '中',
    source_type: '手动创建', category_path: [], severity_level: '', related_device_id: null, description: '',
    reporter: '', reporter_phone: '', reported_at: currentDateTime(), fault_location: '', visit_at: '',
    dispatch_mode: 'pending', contract_exception_reason: '' })
  // 驻场工程师：默认选中负责区域的第一个客户（无负责区域用户不受影响）
  const first = regionCustomers.value[0]
  if (first && !form.customer_id) form.customer_id = first.id
  formVisible.value = true
}

function openEdit(t: Ticket) {
  const path = [t.fault_category_level1, t.fault_category_level2,
    t.fault_category_level3].filter(Boolean) as string[]
  Object.assign(form, {
    id: t.id, title: t.title, customer_id: t.customer_id, customer_name: t.customer?.name || '',
    priority: t.priority, source_type: t.source_type || '手动创建',
    // 历史工单可能只有部分分类；不伪造默认一级，保存前要求重新选完整三级路径。
    category_path: isCompleteCategoryPath(path) ? path : [],
    severity_level: t.severity_level || '',
    related_device_id: t.related_device_id, description: t.description, dispatch_mode: 'pending',
    reporter: t.reporter || '', reporter_phone: t.reporter_phone || '',
    reported_at: t.reported_at ? t.reported_at.replace(' ', 'T') : '',
    fault_location: t.fault_location || '', visit_at: t.visit_at ? t.visit_at.replace(' ', 'T') : '',
    contract_exception_reason: t.contract_exception_reason || '',
  })
  formVisible.value = true
}

async function save() {
  try { await formRef.value?.validate() } catch { return }
  saving.value = true
  try {
    const path = (form.category_path as string[]) || []
    if (!isCompleteCategoryPath(path)) {
      ui.toast('请选择完整的一级、二级、三级故障分类', 'warning')
      saving.value = false
      return
    }
    const payload = { ...form } as Record<string, unknown>
    payload.category_l1 = path[0] || ''
    payload.category_l2 = path[1] || ''
    payload.category_l3 = path[2] || ''
    delete payload.category_path
    if (form.id) {
      await updateTicket(form.id as number, payload)
      ui.toast('工单已更新', 'success')
      formVisible.value = false
    } else {
      const res = await createTicket(payload)
      ui.toast(`工单 ${res.number} 已创建${form.dispatch_mode === 'self_accept' ? '，已由你接单' : ''}`, 'success')
      formVisible.value = false
    }
    tableRef.value?.refresh()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    saving.value = false
  }
}

async function onArchive(t: Ticket) {
  try {
    await ElMessageBox.confirm('归档后生成知识库案例（内容来自诊断/方案/描述），继续吗？', '归档确认',
      { type: 'info' })
  } catch { return }
  try {
    const res = await archiveTicketAsCase(t.id)
    ui.toast(`已归档为知识库案例 #${res.id}`, 'success')
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  }
}

// 筛选 + 导出
function onDateChange(val: [string, string] | null) {
  query.date_from = val?.[0] ?? undefined
  query.date_to = val?.[1] ?? undefined
  reload()
}

// 导出筛选：列选择 + 处理报告包（兼容下载端点继续保留）
const excelExportVisible = ref(false)
const bundleExportVisible = ref(false)

function doExport(kind: 'excel' | 'zip') {
  if (kind === 'excel') excelExportVisible.value = true
  else bundleExportVisible.value = true
}

async function onExcelSubmit(payload: Record<string, unknown>) {
  try {
    const ids = payload.customer_ids as number[] | undefined
    const res = await exportTickets({
      columns: payload.columns,
      customer_id: ids?.length ? ids[0] : undefined,
      date_from: payload.date_from || undefined,
      date_to: payload.date_to || undefined,
    })
    handleExportResult(res, { close: () => { excelExportVisible.value = false } })
    ui.toast('导出成功', 'success')
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  }
}

async function onBundleSubmit(payload: Record<string, unknown>) {
  try {
    const ids = payload.customer_ids as number[] | undefined
    const res = await exportTicketBundle({
      items: payload.items,
      customer_id: ids?.length ? ids[0] : undefined,
      date_from: payload.date_from || undefined,
      date_to: payload.date_to || undefined,
    })
    handleExportResult(res, { close: () => { bundleExportVisible.value = false } })
    ui.toast('报告包已生成，开始下载（一次性链接）', 'success')
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  }
}

function reload() {
  query.incomplete_only = incompleteOnly.value ? 1 : undefined
  tableRef.value?.refresh()
}

onMounted(() => {
  if (props.materialsOnly) return
  fetchTicketDicts().then((d) => (dicts.value = d))
  fetchEntityMeta('ticket')
    .then((metadata) => { listFieldMeta.value = metadata?.profiles.list || [] })
    .catch(() => { /* 兼容滚动发布期间的旧后端 */ })
})
</script>

<style scoped>
.filter-card { margin-bottom: 12px; }
.filter-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.filter-search { width: 180px; max-width: 100%; }
.filter-item { width: 130px; max-width: 100%; }
.date-range { width: 240px; }
.header-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.w-full { width: 100%; }
</style>
