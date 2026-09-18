<template>
  <div class="page-container">
    <CustomerNotifyDialog ref="notifyDialog"
      :enabled-label="fieldLabel('notify_enabled', '启用通知', 'notify')"
      :binding-label="fieldLabel('has_wecom_webhook', '绑定状态', 'notify')" />
    <div class="page-header">
      <h2 class="page-title">客户管理</h2>
      <div class="header-actions">
        <el-button v-if="user.hasPerm('customer:export')" :icon="Download" plain @click="exportVisible = true">导出</el-button>
        <el-button v-if="user.hasPerm('customer:add')" :icon="Download" plain @click="downloadTemplate">导入模板</el-button>
        <el-button v-if="user.hasPerm('customer:add')" :icon="Upload" plain @click="importVisible = true">导入</el-button>
        <el-button v-if="user.hasPerm('customer:add')" type="primary" :icon="Plus" @click="openCreate">
          新建客户
        </el-button>
      </div>
    </div>

    <!-- V24 导出筛选 -->
    <ExportDialog v-model="exportVisible" module="customer" title="导出客户"
      @submit="onExportSubmit" />

    <!-- 导入弹窗 -->
    <el-dialog v-model="importVisible" title="批量导入客户" width="520px" destroy-on-close>
      <el-alert type="info" :closable="false" class="mb-2" show-icon
        title="请先下载导入模板（Excel），按列填写后上传；已存在客户名自动跳过" />
      <div class="mb-2">
        <el-button size="small" link type="primary" @click="downloadTemplate">下载导入模板</el-button>
      </div>
      <el-upload ref="importUploadRef" drag :auto-upload="false" :limit="1" accept=".xlsx,.xls"
        :on-change="onImportFileChange" :on-remove="() => importFile = null">
        <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        <div class="el-upload__text">拖拽或点击选择 Excel 文件</div>
      </el-upload>
      <template #footer>
        <el-button @click="importVisible = false">取消</el-button>
        <el-button type="primary" :loading="importing" @click="doImport">开始导入</el-button>
      </template>
    </el-dialog>

    <!-- 筛选 -->
    <MobileFilterPanel :filters="query">
    <el-card shadow="never" class="filter-card">
      <div class="filter-row">
        <el-input v-model="query.search" placeholder="搜索名称 / 联系人 / 电话" clearable class="filter-search"
          @keyup.enter="reload" @clear="reload" />
        <el-select v-model="query.level" :placeholder="fieldLabel('level', '客户等级', 'list')" clearable class="filter-item" @change="reload">
          <el-option v-for="l in levels" :key="l" :label="CUSTOMER_LEVEL_LABELS[l] || l" :value="l" />
        </el-select>
        <el-select v-model="query.category_id" placeholder="单位类别" clearable class="filter-item" @change="reload">
          <el-option v-for="cat in categories" :key="cat.id" :label="cat.name" :value="cat.id" />
        </el-select>
        <el-button type="primary" plain :icon="Search" @click="reload">查询</el-button>
      </div>
    </el-card>
    </MobileFilterPanel>

    <!-- 列表（按地区折叠：市 → 客户） -->
    <el-card shadow="never" v-loading="treeLoading">
      <GroupTree
        :nodes="tree"
        :leaf-depth="1"
        render-all-nodes
        badge-key="customer_count"
        :default-expanded="hasFilter || !!route.params.id ? 2 : 0"
      >
        <template #leaf="{ node, hasChildren, expanded, toggle }">
          <div class="cust-leaf-wrap">
            <div class="tree-block cust-leaf" @click="toggleDetail(node as Customer)">
              <el-icon
                class="hierarchy-arrow"
                :class="{ expanded, hidden: !hasChildren }"
                @click.stop="hasChildren && toggle?.()"
              ><ArrowRight /></el-icon>
              <el-icon color="var(--itsm-primary)"><Location /></el-icon>
              <span class="tree-name">{{ node.name }}</span>
              <span v-if="node.region_name" class="tree-district">{{ node.region_name }}</span>
              <el-tag size="small" :type="CUSTOMER_LEVEL_TAG[node.level] || 'info'" class="ml-2">
                {{ CUSTOMER_LEVEL_LABELS[node.level] || node.level }}
              </el-tag>
              <el-tag v-if="node.contract_status && node.contract_status !== '未设置合同'" size="small"
                :type="CONTRACT_STATUS_TAG[node.contract_status] || 'info'">
                {{ node.contract_status }}
              </el-tag>
              <el-tag v-if="(node.device_count ?? 0) > 0" size="small" type="info">
                设备 {{ node.device_count }}
              </el-tag>
              <span class="row-actions" @click.stop>
                <el-tooltip content="关闭后停止新增自动巡检任务，已有任务保留。开启后按原频率由定时任务生成；合同过期仍会暂停。">
                  <span class="auto-inspection-control">
                    <span>{{ fieldLabel('auto_inspection_tasks', '自动巡检', 'list') }}</span>
                    <el-switch :model-value="node.auto_inspection_tasks"
                      :aria-label="`${node.name}自动巡检`"
                      :loading="autoInspectionSaving.has(node.id)"
                      :disabled="!user.hasPerm('customer:edit')"
                      @change="toggleAutoInspection(node as Customer, Boolean($event))" />
                    <small v-if="node.auto_inspection_tasks && node.contract_status === '已过期'">到期暂停</small>
                  </span>
                </el-tooltip>
                <el-button v-if="user.hasPerm('customer:notify')" size="small" link type="primary"
                  @click="notifyDialog?.open((node as Customer).id, node.name)">通知设置</el-button>
                <el-button v-if="user.hasPerm('customer:edit')" size="small" link type="primary"
                  @click="editFromRow(node as Customer)">编辑</el-button>
                <el-button v-if="user.hasPerm('customer:delete')" size="small" link type="danger"
                  @click="onDelete(node as Customer)">删除</el-button>
              </span>
            </div>

            <!-- 行内下展开详情 -->
            <div v-if="expandedId === (node as Customer).id" v-loading="detailLoading" class="cust-detail">
              <template v-if="detail">
                <!-- 编辑态：同一布局（概要条+三栏明细）下值变控件，不换布局不弹窗 -->
                <div v-if="editing">
                  <div class="detail-hero">
                    <div class="hero-row1">
                      <el-input v-model="form.name" size="small" class="hero-name-input" placeholder="客户名称" />
                      <el-select v-model="form.level" size="small" style="width: 90px">
                        <el-option v-for="lv in levelOptions" :key="lv.value" :label="lv.label" :value="lv.value" />
                      </el-select>
                      <span class="hero-sep">│</span>
                      <el-cascader v-model="form.regionPath" :options="regionOptions" clearable size="small"
                        style="width: 200px" placeholder="地市 → 区县" />
                      <el-select v-model="form.parent_id" clearable filterable size="small"
                        style="width: 210px" placeholder="上级单位">
                        <el-option v-for="item in parentOptions" :key="item.id"
                          :label="item.name" :value="item.id" />
                      </el-select>
                      <span class="hero-sep">│</span>
                      <span class="hero-stats">
                        <span class="stat">{{ fieldLabel('device_count', '设备数量') }} <b>{{ detail.device_count ?? 0 }}</b></span>
                        <span class="stat">{{ fieldLabel('inspection_count', '巡检数量') }} <b>{{ detail.inspection_count ?? 0 }}</b></span>
                        <span class="stat">{{ fieldLabel('ticket_count', '工单数量') }} <b>{{ detail.ticket_count ?? 0 }}</b></span>
                      </span>
                    </div>
                    <div class="hero-row2">
                      <span class="hero-tag">{{ fieldLabel('contract_status', '合同状态') }}
                        <el-tag size="small" :type="CONTRACT_STATUS_TAG[detail.contract_status] || 'info'">
                          {{ detail.contract_status === '未设置合同' ? '未设置' : detail.contract_status }}
                        </el-tag>
                      </span>
                      <span class="hero-tag">{{ fieldLabel('contract_start_date', '合同开始日期') }}：
                        <el-date-picker v-model="form.contract_start_date" type="date" value-format="YYYY-MM-DD"
                          size="small" style="width: 118px" placeholder="开始" />
                        ~
                        <el-date-picker v-model="form.contract_end_date" type="date" value-format="YYYY-MM-DD"
                          size="small" style="width: 118px" placeholder="结束" />
                      </span>
                      <span class="hero-tag">{{ fieldLabel('has_onsite', '有无驻场', 'form') }}：<el-checkbox v-model="form.has_onsite" size="small" /></span>
                      <span class="hero-tag">{{ fieldLabel('has_drill', '有无攻防演练', 'form') }}：<el-checkbox v-model="form.has_drill" size="small" /></span>
                    </div>
                  </div>

                  <div class="detail-grid3">
                    <div class="grid-col">
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('contact_person', '联系人', 'form') }}</span><el-input v-model="form.contact_person" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('phone', '电话', 'form') }}</span><el-input v-model="form.phone" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('email', '邮箱', 'form') }}</span><el-input v-model="form.email" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('category_name', '单位类别', 'form') }}</span>
                        <el-select v-model="form.category_id" size="small" clearable class="cell-input" placeholder="选择单位类别">
                          <el-option v-for="cat in categories" :key="cat.id" :label="cat.name" :value="cat.id" />
                        </el-select>
                      </div>
                    </div>
                    <div class="grid-col">
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('address', '地址', 'form') }}</span><el-input v-model="form.address" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('office_room', '办公室门牌号', 'form') }}</span><el-input v-model="form.office_room" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('map_location', '地图定位', 'form') }}</span><el-input v-model="form.map_location" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('source', '来源', 'form') }}</span><el-input v-model="form.source" size="small" class="cell-input" /></div>
                    </div>
                    <div class="grid-col">
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('onsite_contact', '驻场联系人', 'form') }}</span><el-input v-model="form.onsite_contact" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('onsite_phone', '驻场联系方式', 'form') }}</span><el-input v-model="form.onsite_phone" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('onsite_office', '驻场办公室', 'form') }}</span><el-input v-model="form.onsite_office" size="small" class="cell-input" /></div>
                      <div class="detail-cell"><span class="cell-label">{{ fieldLabel('remark', '备注', 'form') }}</span><el-input v-model="form.remark" type="textarea" :rows="1" size="small" class="cell-input" /></div>
                    </div>
                  </div>

                  <div class="drawer-actions left">
                    <el-button type="primary" size="small" :loading="saving" @click="save">保存</el-button>
                    <el-button size="small" @click="cancelEdit">取消</el-button>
                  </div>
                </div>

                <!-- 展示态：顶栏概要 + 三栏明细（纯只读，无按钮；编辑走树节点行按钮） -->
                <template v-else>
                <div class="detail-hero">
                  <div class="hero-row1">
                    <span class="hero-name">{{ detail.name }}</span>
                    <el-tag size="small" :type="CUSTOMER_LEVEL_TAG[detail.level] || 'info'">
                      {{ CUSTOMER_LEVEL_LABELS[detail.level] || detail.level }}
                    </el-tag>
                    <span class="hero-sep">│</span>
                    <span class="hero-region">{{ [detail.city, detail.region_name].filter(Boolean).join(' ') || '-' }}</span>
                    <span class="hero-sep">│</span>
                    <span class="hero-region">{{ fieldLabel('hierarchy_path', '层级路径') }}：{{ detail.hierarchy_path }}</span>
                    <span class="hero-sep">│</span>
                    <span class="hero-stats">
                      <span class="stat">{{ fieldLabel('device_count', '设备数量') }} <b>{{ detail.device_count ?? 0 }}</b></span>
                      <span class="stat">{{ fieldLabel('inspection_count', '巡检数量') }} <b>{{ detail.inspection_count ?? 0 }}</b></span>
                      <span class="stat">{{ fieldLabel('ticket_count', '工单数量') }} <b>{{ detail.ticket_count ?? 0 }}</b></span>
                    </span>
                  </div>
                  <div class="hero-row2">
                    <span class="hero-tag">{{ fieldLabel('contract_status', '合同状态') }}
                      <el-tag size="small" :type="CONTRACT_STATUS_TAG[detail.contract_status] || 'info'">
                        {{ detail.contract_status === '未设置合同' ? '未设置' : detail.contract_status }}
                      </el-tag>
                    </span>
                    <span class="hero-tag">{{ fieldLabel('contract_start_date', '合同开始日期') }}：{{ detail.contract_start_date || '-' }} ~ {{ detail.contract_end_date || '-' }}</span>
                    <span class="hero-tag">{{ fieldLabel('has_onsite', '有无驻场') }}：<el-tag size="small" :type="detail.has_onsite ? 'success' : 'info'">{{ detail.has_onsite ? '有' : '无' }}</el-tag></span>
                    <span class="hero-tag">{{ fieldLabel('has_drill', '有无攻防演练') }}：<el-tag size="small" :type="detail.has_drill ? 'warning' : 'info'">{{ detail.has_drill ? '有' : '无' }}</el-tag></span>
                  </div>
                </div>

                <div class="detail-grid3">
                  <div class="grid-col">
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('contact_person', '联系人') }}</span><span class="cell-value">{{ detail.contact_person || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('phone', '电话') }}</span><span class="cell-value">{{ detail.phone || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('email', '邮箱') }}</span><span class="cell-value">{{ detail.email || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('category_name', '单位类别') }}</span><span class="cell-value">{{ detail.category_name || '-' }}</span></div>
                  </div>
                  <div class="grid-col">
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('address', '地址') }}</span><span class="cell-value">{{ detail.address || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('office_room', '办公室门牌号') }}</span><span class="cell-value">{{ detail.office_room || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('map_location', '地图定位') }}</span><span class="cell-value">{{ detail.map_location || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('source', '来源') }}</span><span class="cell-value">{{ detail.source || '-' }}</span></div>
                  </div>
                  <div class="grid-col">
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('onsite_contact', '驻场联系人') }}</span><span class="cell-value">{{ detail.onsite_contact || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('onsite_phone', '驻场联系方式') }}</span><span class="cell-value">{{ detail.onsite_phone || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('onsite_office', '驻场办公室') }}</span><span class="cell-value">{{ detail.onsite_office || '-' }}</span></div>
                    <div class="detail-cell"><span class="cell-label">{{ fieldLabel('remark', '备注') }}</span><span class="cell-value">{{ detail.remark || '-' }}</span></div>
                  </div>
                </div>
                </template>
              </template>
            </div>
          </div>
        </template>
      </GroupTree>
      <el-empty v-if="!treeLoading && !tree.length" description="暂无客户" :image-size="60" />
    </el-card>

    <!-- 新建/编辑弹窗 -->
    <el-dialog v-model="formVisible" :title="form.id ? '编辑客户' : '新建客户'" width="720px" top="5vh" destroy-on-close>
      <el-form ref="formRef" :model="form" :rules="formRules" label-width="110px" size="default">
        <el-row :gutter="16">
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('name', '客户名称', 'form')" prop="name">
              <el-input v-model="form.name" placeholder="必填" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('level', '客户等级', 'form')">
              <el-select v-model="form.level" class="w-full">
                <el-option v-for="lv in levelOptions" :key="lv.value" :label="lv.label" :value="lv.value" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('parent_name', '上级单位', 'form')">
              <el-select v-model="form.parent_id" clearable filterable class="w-full">
                <el-option v-for="item in parentOptions" :key="item.id"
                  :label="item.name" :value="item.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('contact_person', '联系人', 'form')">
              <el-input v-model="form.contact_person" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('phone', '电话', 'form')">
              <el-input v-model="form.phone" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('email', '邮箱', 'form')">
              <el-input v-model="form.email" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('category_name', '单位类别', 'form')">
              <el-select v-model="form.category_id" clearable class="w-full" placeholder="选择单位类别">
                <el-option v-for="cat in categories" :key="cat.id" :label="cat.name" :value="cat.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :xs="24">
            <el-form-item :label="fieldLabel('region_name', '所属地区', 'form')">
              <el-cascader v-model="form.regionPath" :options="regionOptions" clearable class="w-full"
                placeholder="地市 → 区县" />
            </el-form-item>
          </el-col>
          <el-col :xs="24">
            <el-form-item :label="fieldLabel('address', '地址', 'form')">
              <el-input v-model="form.address" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('contract_start_date', '合同开始日期', 'form')">
              <el-date-picker v-model="form.contract_start_date" type="date" value-format="YYYY-MM-DD"
                class="w-full" placeholder="如 2026-01-01" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('contract_end_date', '合同结束日期', 'form')">
              <el-date-picker v-model="form.contract_end_date" type="date" value-format="YYYY-MM-DD"
                class="w-full" placeholder="如 2026-12-31" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('office_room', '办公室门牌号', 'form')">
              <el-input v-model="form.office_room" placeholder="如 A栋 3F-301" />
            </el-form-item>
          </el-col>
          <el-col :xs="24" :sm="12">
            <el-form-item :label="fieldLabel('map_location', '地图定位', 'form')">
              <el-input v-model="form.map_location" placeholder="经纬度或地图链接（外网工单可查看）" />
            </el-form-item>
          </el-col>
          <el-col :xs="24">
            <el-form-item :label="fieldLabel('has_onsite', '有无驻场', 'form')">
              <el-checkbox v-model="form.has_onsite">有驻场</el-checkbox>
            </el-form-item>
          </el-col>
          <template v-if="form.has_onsite">
            <el-col :xs="24" :sm="12">
              <el-form-item :label="fieldLabel('onsite_contact', '驻场联系人', 'form')">
                <el-input v-model="form.onsite_contact" />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12">
              <el-form-item :label="fieldLabel('onsite_phone', '驻场联系方式', 'form')">
                <el-input v-model="form.onsite_phone" />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :sm="12">
              <el-form-item :label="fieldLabel('onsite_office', '驻场办公室', 'form')">
                <el-input v-model="form.onsite_office" />
              </el-form-item>
            </el-col>
          </template>
          <el-col :xs="24">
            <el-form-item :label="fieldLabel('has_drill', '有无攻防演练', 'form')">
              <el-checkbox v-model="form.has_drill">有攻防演练</el-checkbox>
            </el-form-item>
          </el-col>
          <el-col :xs="24">
            <el-form-item :label="fieldLabel('remark', '备注', 'form')">
              <el-input v-model="form.remark" type="textarea" :rows="2" />
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import MobileFilterPanel from '@/components/MobileFilterPanel.vue'
import CustomerNotifyDialog from '@/components/CustomerNotifyDialog.vue'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import type { UploadFile } from 'element-plus/es/components/upload'
import { ref, reactive, computed, onMounted } from 'vue'
import { Plus, Search, Download, Upload, UploadFilled, Location, ArrowRight } from '@element-plus/icons-vue'
import { useRoute } from 'vue-router'
import GroupTree from '@/components/GroupTree.vue'
import ExportDialog from '@/components/ExportDialog.vue'
import { entityFieldLabel, fetchEntityMeta, type EntityMeta } from '@/api/meta'
import { useUserStore } from '@/stores/user'
import { useUiStore } from '@/stores/ui'
import { handleExportResult } from '@/utils/export'
import { downloadImportTemplate } from '@/utils/importTemplate'
import {
  setCustomerAutoInspection, fetchCustomer, createCustomer, updateCustomer, deleteCustomer,
  fetchCustomerDicts, fetchCustomerTree, exportCustomers, importCustomers,
  CUSTOMER_LEVEL_TAG, CUSTOMER_LEVEL_LABELS, CONTRACT_STATUS_TAG,
  type Customer, type CustomerDicts, type CustomerForm, type CustomerTreeGroup, type RegionItem,
} from '@/api/customers'

const route = useRoute()
const notifyDialog = ref<InstanceType<typeof CustomerNotifyDialog>>()
const user = useUserStore()
const ui = useUiStore()
const metadata = ref<EntityMeta>()
const autoInspectionSaving = ref(new Set<number>())
async function toggleAutoInspection(customer: Customer, enabled: boolean) {
  if (autoInspectionSaving.value.has(customer.id)) return
  autoInspectionSaving.value.add(customer.id)
  try {
    const result = await setCustomerAutoInspection(customer.id, enabled)
    customer.auto_inspection_tasks = result.auto_inspection_tasks
    if (detail.value?.id === customer.id) detail.value.auto_inspection_tasks = result.auto_inspection_tasks
    ui.toast(enabled ? '自动巡检已开启，将按原配置定时生成' : '自动巡检已关闭，已有任务保留', 'success')
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    autoInspectionSaving.value.delete(customer.id)
  }
}

function fieldLabel(key: string, fallback: string, profile = 'detail') {
  return entityFieldLabel(metadata.value, key, fallback, profile)
}

// ==================== 导入 / 导出 ====================
const importVisible = ref(false)
const importing = ref(false)
const importUploadRef = ref()
const importFile = ref<File | null>(null)

function onImportFileChange(f: UploadFile) {
  importFile.value = f.raw ?? null
}

function downloadTemplate() {
  downloadImportTemplate('customer')
}

// V24 导出筛选：列选择 + 创建时间范围
const exportVisible = ref(false)

async function onExportSubmit(payload: Record<string, unknown>) {
  try {
    const res = await exportCustomers({
      columns: payload.columns,
      date_from: payload.date_from || undefined,
      date_to: payload.date_to || undefined,
    })
    handleExportResult(res, { close: () => { exportVisible.value = false } })
    ui.toast('导出成功', 'success')
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  }
}

async function doImport() {
  if (!importFile.value) {
    ui.toast('请选择 Excel 文件', 'warning')
    return
  }
  importing.value = true
  try {
    const fd = new FormData()
    fd.append('import_file', importFile.value)
    const res = await importCustomers(fd)
    let msg = `导入完成：成功 ${res.created} 条`
    if (res.unknown_categories.length) {
      msg += `；未识别单位类别（已留空）：${res.unknown_categories.join('、')}`
    }
    ui.toast(msg, res.unknown_categories.length ? 'warning' : 'success')
    importVisible.value = false
    loadTree()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    importing.value = false
  }
}
const dicts = ref<CustomerDicts | null>(null)

const categories = computed(() => dicts.value?.customer_categories || [])
const levels = computed(() => dicts.value?.levels || [])
const levelOptions = [
  { value: 'auto', label: '自动' },
  { value: '核心', label: '核心' },
  { value: '重点', label: '重点' },
  { value: '常规', label: '常规' },
]

const regionOptions = computed(() => {
  const regions = dicts.value?.regions || []
  return regions
    .filter((r: RegionItem) => !r.parent_id)
    .map((city: RegionItem) => ({
      value: city.id,
      label: city.name,
      children: regions.filter((r: RegionItem) => r.parent_id === city.id)
        .map((d: RegionItem) => ({ value: d.id, label: d.name })),
    }))
})

const query = reactive<Record<string, unknown>>({ search: '', level: '', category_id: undefined })

// ==================== 地区折叠树 ====================
const tree = ref<CustomerTreeGroup[]>([])
const treeLoading = ref(false)
const hasFilter = computed(() =>
  Boolean(query.search || query.level || query.category_id))

async function loadTree() {
  treeLoading.value = true
  try {
    const res = await fetchCustomerTree({
      search: query.search as string || undefined,
      level: query.level as string || undefined,
      category_id: query.category_id as number | undefined,
    })
    tree.value = res.tree
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    treeLoading.value = false
  }
}

// 详情（行内下展开）
const expandedId = ref<number | null>(null)
const detailLoading = ref(false)
const detail = ref<Customer | null>(null)
// 行内就地编辑：详情展开后点「编辑」直接切换为行内表单（不弹窗）
const editing = ref(false)

async function toggleDetail(row: { id: number }) {
  if (expandedId.value === row.id) {
    collapseDetail()
    return
  }
  expandedId.value = row.id
  editing.value = false   // 展开其他客户 → 默认展示态
  detailLoading.value = true
  try {
    detail.value = await fetchCustomer(row.id)
  } catch { /* toast */ } finally {
    detailLoading.value = false
  }
}

function collapseDetail() {
  expandedId.value = null
  detail.value = null
  editing.value = false
}

// 支持 /app/customers/:id 直达（全局搜索跳转）
onMounted(() => {
  const id = Number(route.params.id)
  if (id && !Number.isNaN(id)) toggleDetail({ id })
})

// 表单
interface CustomerFormModel {
  id?: number
  name: string
  contact_person: string
  phone: string
  email: string
  category_id: number | null
  parent_id: number | null
  level: string
  address: string
  source: string
  contract_start_date: string
  contract_end_date: string
  office_room: string
  map_location: string
  regionPath: number[]
  has_onsite: boolean
  onsite_contact: string
  onsite_phone: string
  onsite_office: string
  has_drill: boolean
  remark: string
}

const formVisible = ref(false)
const saving = ref(false)
const formRef = ref()
const form = reactive<CustomerFormModel>(blankForm())

function blankForm(): CustomerFormModel {
  return {
    id: undefined, name: '', contact_person: '', phone: '', email: '',
    category_id: null, parent_id: null, level: 'auto', address: '', source: '', contract_start_date: '',
    contract_end_date: '', office_room: '', map_location: '', regionPath: [],
    has_onsite: false, onsite_contact: '', onsite_phone: '', onsite_office: '',
    has_drill: false, remark: '',
  }
}

const formRules = { name: [{ required: true, message: '请输入客户名称', trigger: 'blur' }] }

function descendantIds(rootId: number | undefined) {
  const result = new Set<number>()
  if (!rootId) return result
  const walk = (nodes: CustomerTreeGroup[]) => {
    for (const node of nodes) {
      if (node.parent_id === rootId || result.has(node.parent_id || -1)) result.add(node.id)
      if (node.children?.length) walk(node.children)
    }
  }
  walk(tree.value)
  return result
}

const parentOptions = computed(() => {
  const excluded = descendantIds(form.id)
  return (dicts.value?.customers || []).filter((item) => item.id !== form.id && !excluded.has(item.id))
})

function regionPathOf(regionId: number | null | undefined): number[] {
  if (!regionId) return []
  const r = dicts.value?.regions.find((x: RegionItem) => x.id === regionId)
  if (!r) return []
  return r.parent_id ? [r.parent_id, r.id] : [r.id]
}

function openCreate() {
  Object.assign(form, blankForm())
  editing.value = false
  formVisible.value = true
}

/** 行内就地编辑：用已展开的详情填充表单，切换到编辑态（不弹窗、不换布局，值原位变控件） */
function startEdit() {
  const c = detail.value
  if (!c) return
  Object.assign(form, blankForm(), {
    id: c.id, name: c.name, contact_person: c.contact_person, phone: c.phone, email: c.email,
    category_id: c.category_id, parent_id: c.parent_id, level: c.level || '常规', address: c.address, source: c.source || '',
    contract_start_date: c.contract_start_date || '', contract_end_date: c.contract_end_date || '',
    office_room: c.office_room || '', map_location: c.map_location || '',
    regionPath: regionPathOf(c.region_id),
    has_onsite: c.has_onsite, onsite_contact: c.onsite_contact, onsite_phone: c.onsite_phone,
    onsite_office: c.onsite_office, has_drill: c.has_drill, remark: c.remark,
  })
  editing.value = true
}

/** 树节点行直接点「编辑」：先展开详情再进入行内编辑态 */
async function editFromRow(c: Customer) {
  if (expandedId.value !== c.id) {
    await toggleDetail({ id: c.id })
  }
  if (detail.value) startEdit()
}

/** 取消行内编辑：切回展示态，不保存 */
function cancelEdit() {
  editing.value = false
}

async function save() {
  // 编辑态已无 el-form（值变控件直接 div）：name 必填手动校验；新建弹窗仍有 el-form
  if (formRef.value) {
    try { await formRef.value.validate() } catch { return }
  } else if (!(form.name || '').trim()) {
    ui.toast('客户名称不能为空', 'warning')
    return
  }
  saving.value = true
  try {
    const path = form.regionPath
    const payload: CustomerForm = {
      name: form.name, contact_person: form.contact_person, phone: form.phone,
      email: form.email, category_id: form.category_id, level: form.level,
      parent_id: form.parent_id,
      region_id: path.length ? path[path.length - 1] : null,
      address: form.address, has_onsite: form.has_onsite,
      onsite_contact: form.onsite_contact, onsite_phone: form.onsite_phone,
      onsite_office: form.onsite_office, has_drill: form.has_drill, remark: form.remark,
      contract_start_date: form.contract_start_date || undefined,
      contract_end_date: form.contract_end_date || undefined,
      office_room: form.office_room, map_location: form.map_location,
      source: form.source || undefined,
    }
    if (form.id) {
      await updateCustomer(form.id, payload)
      ui.toast('客户已更新', 'success')
    } else {
      await createCustomer(payload)
      ui.toast('客户已创建', 'success')
    }
    formVisible.value = false
    // 行内编辑保存：切回展示态并刷新详情（保持展开，数值最新）
    if (form.id && editing.value) {
      editing.value = false
      try {
        detail.value = await fetchCustomer(form.id)
      } catch { /* toast */ }
    }
    loadTree()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  } finally {
    saving.value = false
  }
}

async function onDelete(c: Customer) {
  try {
    await ElMessageBox.confirm(`确定删除客户「${c.name}」吗？`, '删除确认', { type: 'warning' })
  } catch { return }
  try {
    await deleteCustomer(c.id)
    ui.toast('已删除', 'success')
    if (expandedId.value === c.id) collapseDetail()
    loadTree()
  } catch (e) {
    ui.toast((e as Error).message, 'error')
  }
}

function reload() { loadTree() }

onMounted(() => {
  fetchEntityMeta('customer').then((result) => { metadata.value = result })
  fetchCustomerDicts().then((d) => (dicts.value = d))
  loadTree()
})
</script>

<style scoped>
.auto-inspection-control { display: inline-flex; align-items: center; gap: 6px; min-height: 44px; }
.filter-card { margin-bottom: 12px; }
.filter-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.filter-search { width: 220px; max-width: 100%; }
.filter-item { width: 140px; max-width: 100%; }
.header-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.w-full { width: 100%; }
.drawer-actions { display: flex; gap: 8px; justify-content: flex-end; margin-top: 16px; }
.cust-leaf-wrap { margin-bottom: 8px; }
.cust-leaf {
  display: flex; align-items: center; gap: 8px; padding: 9px 12px;
  font-size: 13px; cursor: pointer; border: 1px solid var(--itsm-border);
  border-radius: 8px; margin-bottom: 8px;
}
.cust-leaf:hover { background: var(--el-fill-color-light); }
.hierarchy-arrow {
  color: var(--itsm-text-muted); font-size: 13px; transition: transform 0.2s;
}
.hierarchy-arrow.expanded { transform: rotate(90deg); }
.hierarchy-arrow.hidden { visibility: hidden; }
.cust-detail {
  border: 1px solid var(--itsm-border);
  border-top: 2px solid var(--el-color-primary);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 8px;
  background: var(--itsm-card-bg);
  min-height: 60px;
}
.inline-edit { padding: 4px 0; }
.inline-edit :deep(.el-form-item) { margin-bottom: 10px; }
/* 详情展示态：顶栏概要 + 三栏明细 */
.detail-hero {
  border: 1px solid var(--itsm-border); border-radius: 8px; padding: 10px 12px; margin-bottom: 8px;
  background: var(--el-color-primary-light-9);
}
.hero-row1 { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.hero-name { font-size: 16px; font-weight: 700; }
.hero-name-input { width: 220px; }
.hero-sep { color: var(--itsm-border); font-weight: 600; }
.hero-region { color: var(--itsm-text-muted); font-size: 13px; }
.hero-stats { display: flex; gap: 12px; font-size: 13px; color: var(--itsm-text-muted); }
.hero-stats .stat b { font-size: 15px; color: var(--itsm-text); }
.hero-row2 { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; margin-top: 8px; font-size: 12px; color: var(--itsm-text-muted); }
.hero-tag { display: inline-flex; align-items: center; gap: 4px; }
.detail-grid3 {
  display: grid; grid-template-columns: repeat(3, 1fr); gap: 0 20px;
  border: 1px solid var(--itsm-border); border-radius: 8px; padding: 10px 12px;
}
.grid-col { min-width: 0; }
.grid-col + .grid-col { border-left: 1px dashed var(--itsm-border); padding-left: 20px; }
.detail-cell { line-height: 1.7; display: flex; align-items: center; gap: 6px; }
.cell-label { color: var(--itsm-text-muted); font-size: 12px; flex-shrink: 0; width: 92px; }
.cell-value { font-size: 13px; word-break: break-all; }
/* 编辑态：值变控件，小号紧凑与展示对齐 */
.cell-input { flex: 1; min-width: 0; }
/* 操作按钮左对齐（不右下角） */
.drawer-actions.left { justify-content: flex-start; }
@media (max-width: 767px) {
  .detail-grid3 { grid-template-columns: 1fr; }
  .grid-col + .grid-col { border-left: none; padding-left: 0; border-top: 1px dashed var(--itsm-border); padding-top: 6px; }
  .hero-stats { margin-left: 0; }
}
.ml-2 { margin-left: 4px; }
.tree-name { font-weight: 600; flex-shrink: 0; }
.tree-district { font-size: 12px; color: var(--itsm-text-muted); font-weight: 400; }
@media (max-width: 767px) {
  .cust-leaf { flex-wrap: wrap; gap: 8px; min-height: 44px; }
  .cust-leaf .tree-name { flex: 1 1 180px; min-width: 0; white-space: normal; overflow-wrap: anywhere; }
  .cust-leaf .row-actions { display: flex; flex: 1 1 100%; flex-wrap: wrap; gap: 8px; }
  .cust-leaf .row-actions .el-button { min-height: 44px; margin-left: 0; flex: 1; }
}
</style>
