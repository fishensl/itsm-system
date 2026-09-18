<template>
  <section class="command-library">
    <div class="library-actions">
      <el-button :loading="loading" @click="reload">加载规范命令库</el-button>
      <el-button v-if="canPublish" @click="edit()">编制新命令单</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <template v-if="loaded">
      <el-select v-model="selectedId" filterable clearable placeholder="按型号、固件选择已验证的命令单" class="profile-select" :disabled="busy">
        <el-option v-for="item in profiles" :key="item.id" :value="item.id" :label="`${item.vendor} ${item.model} / ${item.firmware} · ${item.name} · v${item.id}${item.disabled ? ' 已停用' : !item.published ? ' 草稿' : ''}`" />
      </el-select>
      <p v-if="!profiles.length">暂无可用命令单。设备型号待适配；可人工核对手册后使用下方单条查询。</p>
      <template v-if="selected">
        <p>手册依据：{{ selected.manual_source }}</p>
        <p>验证记录：{{ selected.validation_note }}</p>
        <el-checkbox v-model="confirmed" :disabled="busy">已核对当前设备型号、固件及串口参数与此版本一致</el-checkbox>
        <div v-for="(item, index) in selected.commands" :key="index" class="command-row">
          <div><strong>{{ categories[item.category] }} · {{ item.label }}</strong><code>{{ item.command }}</code></div>
          <el-button :disabled="busy || !confirmed || !selected.published || selected.disabled" @click="$emit('choose', selected, item)">使用此条</el-button>
        </div>
        <div class="library-actions">
          <el-button :disabled="!selected.published || selected.disabled" @click="exportSheet">导出规范命令单</el-button>
          <el-button v-if="canPublish" @click="edit(selected)">复制为新版本</el-button>
          <el-button v-if="canPublish && !selected.published && !selected.disabled" @click="transition('publish')">确认验证并发布</el-button>
          <el-button v-if="canPublish && !selected.disabled" @click="transition('disable')">停用版本</el-button>
        </div>
      </template>
    </template>
    <el-dialog v-model="editing" title="编制规范命令单（保存为独立草稿版本）" width="min(760px, 95vw)" append-to-body :close-on-click-modal="false">
      <el-form label-position="top">
        <div class="profile-grid">
          <el-form-item v-for="field in fields" :key="field.key" :label="field.label"><el-input v-model="draft[field.key]" :maxlength="field.max" /></el-form-item>
          <el-form-item label="波特率 · 8N1 / 无流控"><el-select v-model="draft.baud_rate"><el-option v-for="rate in [9600,19200,38400,57600,115200]" :key="rate" :value="rate" :label="String(rate)" /></el-select></el-form-item>
          <el-form-item label="输出编码"><el-select v-model="draft.encoding"><el-option label="UTF-8" value="utf-8" /><el-option label="GB18030" value="gb18030" /></el-select></el-form-item>
        </div>
        <div v-for="(item, index) in draft.commands" :key="index" class="command-editor">
          <el-select v-model="item.category" aria-label="资料分类"><el-option v-for="(label, key) in categories" :key="key" :label="label" :value="key" /></el-select>
          <el-input v-model="item.label" placeholder="命令用途名称" maxlength="128" />
          <el-input v-model="item.command" placeholder="单条 show / display 查询命令" maxlength="190" />
          <el-select v-if="item.category === 'config'" v-model="item.subtype" placeholder="配置类型"><el-option label="运行配置" value="running" /><el-option label="启动配置" value="startup" /></el-select>
          <el-button @click="draft.commands.splice(index, 1)">移除此条</el-button>
        </div>
        <el-button :disabled="draft.commands.length >= 100" @click="draft.commands.push({ category: 'inspection_status', label: '', command: '', subtype: '' })">添加命令</el-button>
      </el-form>
      <p>不支持脚本、命令连接符、修改配置或无界诊断。发布表示管理人员已按手册和实机核验，系统不会代替验证。</p>
      <el-alert v-if="editorError" :title="editorError" type="error" :closable="false" />
      <template #footer><el-button @click="editing = false">取消</el-button><el-button type="primary" :loading="saving" @click="saveDraft">保存草稿版本</el-button></template>
    </el-dialog>
  </section>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useUserStore } from '@/stores/user'
import { fetchCommandProfiles, createCommandProfile, publishCommandProfile, type CommandProfile, type ProfileCommand, type CaptureCategoryCode, type ProfileTextField } from '@/api/commandProfiles'
defineProps<{ busy: boolean }>()
defineEmits<{ (e: 'choose', profile: CommandProfile, command: ProfileCommand): void }>()
const canPublish = computed(() => useUserStore().hasPerm('inspection:profile:publish'))
const profiles = ref<CommandProfile[]>([]), selectedId = ref<number>(), selected = computed(() => profiles.value.find(p => p.id === selectedId.value))
const categories = ref<Record<CaptureCategoryCode, string>>({ config: '配置', inspection_status: '状态巡检', routing: '路由', interface_status: '接口状态' })
const loading = ref(false), loaded = ref(false), error = ref(''), confirmed = ref(false), editing = ref(false), saving = ref(false), editorError = ref('')
watch(selectedId, () => { confirmed.value = false })
const fields = ref<ProfileTextField[]>([])
function empty(): CommandProfile { return { id: 0, parent_id: null, name: '', vendor: '', model: '', firmware: '', manual_source: '', validation_note: '', baud_rate: 9600, encoding: 'utf-8', commands: [], published: false, disabled: false } }
const draft = ref(empty())
async function reload() {
  loading.value = true; error.value = ''
  try { const data = await fetchCommandProfiles(); profiles.value = data.items; categories.value = data.categories; fields.value = data.fields; loaded.value = true }
  catch (e) { error.value = (e as Error).message }
  finally { loading.value = false }
}
async function edit(profile?: CommandProfile) { if (!loaded.value) await reload(); if (!loaded.value) return; draft.value = profile ? { ...profile, parent_id: profile.id, commands: profile.commands.map(c => ({ ...c })) } : empty(); editorError.value = ''; editing.value = true }
async function saveDraft() {
  saving.value = true; editorError.value = ''
  try { const result = await createCommandProfile(draft.value); editing.value = false; await reload(); selectedId.value = result.id }
  catch (e) { editorError.value = (e as Error).message }
  finally { saving.value = false }
}
async function transition(action: 'publish' | 'disable') {
  if (!selected.value) return
  try { await publishCommandProfile(selected.value.id, action); await reload() }
  catch (e) { error.value = (e as Error).message }
}
function exportSheet() {
  const profile = selected.value!
  const text = [`# ${profile.name} · 版本 ${profile.id}`, `${profile.vendor} ${profile.model} / ${profile.firmware}`, `串口：${profile.baud_rate} / 8N1 / 无流控 / ${profile.encoding}`, `依据：${profile.manual_source}`, `验证：${profile.validation_note}`, '', ...Object.entries(categories.value).flatMap(([key, label]) => [`## ${label}`, ...profile.commands.filter(c => c.category === key).flatMap(c => [`${c.label} ${c.subtype}`, c.command, ''])])].join('\n')
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' })), anchor = document.createElement('a')
  anchor.href = url; anchor.download = `规范命令单_v${profile.id}.txt`; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
}
</script>
<style scoped>
.command-library { margin-block: 12px; }.library-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-block: 12px; }.library-actions .el-button { margin: 0; min-height: 44px; }.profile-select { width: 100%; }.profile-grid { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(100%,240px),1fr)); gap: 12px; }.command-row { display: flex; gap: 12px; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--el-border-color); padding: 12px 0; }.command-row div { min-width: 0; overflow-wrap: anywhere; }.command-row code { display: block; white-space: pre-wrap; }.command-editor { display: grid; gap: 8px; border: 1px solid var(--el-border-color); padding: 12px; margin-block: 12px; }
</style>
