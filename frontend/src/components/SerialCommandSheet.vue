<template>
  <section class="serial-sheet">
    <h3>规范命令单 · 串口验证</h3>
    <el-alert title="手动执行查询命令，按类别保存。本页记录仅保留在当前窗口，请及时导出；需人工核对型号、固件与命令适用性。" :closable="false" />
    <CommandProfileLibrary :busy="active || !!output" @choose="chooseProfile" />
    <el-form label-position="top" class="serial-fields">
      <el-form-item label="设备名称 / 型号"><el-input v-model="device" :disabled="active || !!output" maxlength="80" /></el-form-item>
      <el-form-item label="客户名称"><el-input v-model="customer" :disabled="active || !!output" maxlength="80" /></el-form-item>
      <el-form-item label="任务名称"><el-input v-model="taskName" :disabled="active || !!output" maxlength="100" /></el-form-item>
      <el-form-item label="资料分类"><el-select v-model="category" :disabled="active || !!output" @change="profileId = undefined; subtype = ''"><el-option v-for="c in captureCategories" :key="c" :label="c" :value="c" /></el-select></el-form-item>
      <el-form-item label="波特率（8N1，无流控）"><el-select v-model="baud" :disabled="connected"><el-option v-for="v in [9600, 19200, 38400, 57600, 115200]" :key="v" :value="v" :label="String(v)" /></el-select></el-form-item>
      <el-form-item label="输出编码"><el-select v-model="encoding" :disabled="connected"><el-option label="UTF-8" value="utf-8" /><el-option label="GB18030" value="gb18030" /></el-select></el-form-item>
    </el-form>
    <p v-if="!supported">此环境不能调用 Web Serial。可复制规范查询命令到终端，再将输出粘贴到对应分类导出。</p>
    <div class="serial-actions">
      <el-button :disabled="!supported || connected || busy" @click="connect">选择串口并连接</el-button>
      <el-button :disabled="!connected || busy" @click="disconnect">断开连接</el-button>
      <span>{{ connected ? '已连接' : '未连接' }}</span>
    </div>
    <el-form label-position="top">
      <el-form-item label="规范查询命令（人工核对后逐条执行）"><el-input v-model="command" :disabled="active || !!output" placeholder="粘贴设备手册中的 show / display 查询命令" maxlength="190" @input="profileId = undefined; subtype = ''" /></el-form-item>
    </el-form>
    <div class="serial-actions">
      <el-button @click="copy">复制命令</el-button>
      <el-button type="primary" :disabled="!connected || active || busy || !device.trim()" @click="execute">执行此条命令</el-button>
      <el-button :disabled="!connected || !active || busy" @click="more">下一页（空格）</el-button>
      <el-button :disabled="!active || busy" @click="finish">输出已结束，完成本条</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <pre v-if="connected && !active" class="serial-console">{{ terminal || '等待设备输出；请使用已有只读会话。本验证页不保存或发送登录凭证。' }}</pre>
    <el-input v-model="output" type="textarea" :rows="10" :readonly="connected" placeholder="无串口时粘贴本类别的终端输出" />
    <div class="serial-actions">
      <el-button :disabled="!output || active || !device.trim()" @click="save">导出 {{ category }}{{ complete ? '' : '（未完成）' }}</el-button>
      <el-button v-if="!connected" :disabled="!output" @click="complete = true">确认粘贴内容完整</el-button>
      <el-button :disabled="active" @click="reset">新建分类记录</el-button>
    </div>
  </section>
</template>
<script setup lang="ts">
import { ref, watch, onBeforeUnmount } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import CommandProfileLibrary from './CommandProfileLibrary.vue'
import type { CommandProfile, ProfileCommand } from '@/api/commandProfiles'
import { captureCategories, captureFilename, SerialCapture, validateReadCommand, type CaptureCategory, type SerialProvider } from '@/utils/serialCapture'
const device = ref(''), category = ref<CaptureCategory>('配置'), baud = ref(9600), encoding = ref('utf-8'), command = ref('')
const customer = ref(''), taskName = ref(''), profileId = ref<number>(), subtype = ref('')
let executedAt: Date | undefined
function chooseProfile(profile: CommandProfile, item: ProfileCommand) {
  if (active.value || output.value) return
  if (connected.value && (baud.value !== profile.baud_rate || encoding.value !== profile.encoding)) { error.value = '请先断开串口，再应用不同串口参数的命令单'; return }
  const labels = { config: '配置', inspection_status: '状态巡检', routing: '路由', interface_status: '接口状态' } as const
  category.value = labels[item.category]; command.value = item.command; baud.value = profile.baud_rate; encoding.value = profile.encoding
  profileId.value = profile.id; subtype.value = item.subtype
}
const output = ref(''), terminal = ref(''), error = ref(''), active = ref(false), connected = ref(false), busy = ref(false), complete = ref(false)
const supported = window.isSecureContext && 'serial' in navigator
let connection: SerialCapture | undefined
let truncated = false, saved = false
watch(output, () => { complete.value = false; saved = false }, { flush: 'sync' })
async function connect() {
  busy.value = true; error.value = ''
  try {
    await connection?.close().catch(() => {})
    const port = await (navigator as Navigator & { serial: SerialProvider }).serial.requestPort()
    connection = new SerialCapture(port, (text) => {
      if (!active.value) { terminal.value = (terminal.value + text).slice(-8000); return }
      if (output.value.length + text.length > 1024 * 1024) { truncated = true; error.value = '输出超过 1 MiB，已截断，不能标记为完整' }
      output.value = (output.value + text).slice(0, 1024 * 1024)
    }, (message) => { error.value = message; active.value = false; complete.value = false; connected.value = false })
    await connection.open(baud.value, encoding.value); connected.value = true
  } catch (e) { error.value = (e as Error).message; await connection?.close().catch(() => {}); connection = undefined }
  finally { busy.value = false }
}
async function disconnect() {
  busy.value = true
  if (active.value) complete.value = false
  active.value = false
  try { await connection?.close() } catch (e) { error.value = (e as Error).message }
  finally { connection = undefined; connected.value = false; busy.value = false }
}
async function execute() {
  error.value = ''
  try {
    validateReadCommand(command.value)
    if (output.value && !saved) throw new Error('请先导出当前记录或点击“新建分类记录”')
    output.value = ''; complete.value = false; truncated = false; saved = false; active.value = true; busy.value = true
    executedAt = new Date()
    await connection!.send(command.value)
  } catch (e) { active.value = false; error.value = (e as Error).message }
  finally { busy.value = false }
}
async function more() { busy.value = true; try { await connection!.send('', true) } catch (e) { error.value = (e as Error).message } finally { busy.value = false } }
function finish() { active.value = false; complete.value = !truncated && !!output.value }
async function copy() { try { await navigator.clipboard.writeText(validateReadCommand(command.value)) } catch (e) { error.value = (e as Error).message } }
function save() {
  const blob = new Blob([`客户：${customer.value}\n任务：${taskName.value}\n设备：${device.value}\n分类：${category.value}\n配置类型：${subtype.value || '未指定'}\n命令版本：${profileId.value || '人工命令，未关联模板'}\n执行时间：${executedAt?.toISOString() || '人工导入，待补录'}\n命令：${command.value}\n完整性：${complete.value ? '人工确认完整' : '未完成'}\n\n${output.value}`], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob), anchor = document.createElement('a')
  anchor.href = url; anchor.download = captureFilename(device.value, category.value, complete.value, executedAt || new Date(), crypto.randomUUID(), { customer: customer.value, task: taskName.value, subtype: subtype.value }); anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000); saved = true
}
function reset() { if (output.value && !saved && !window.confirm('当前记录尚未导出，确定清空？')) return; output.value = ''; complete.value = false; saved = false; truncated = false; executedAt = undefined }
function warnLeave(e: BeforeUnloadEvent) { if (active.value || (output.value && !saved)) { e.preventDefault(); e.returnValue = '' } }
window.addEventListener('beforeunload', warnLeave)
onBeforeRouteLeave(() => !(active.value || (output.value && !saved)) || window.confirm('当前串口记录尚未保存，确定离开？'))
onBeforeUnmount(() => { window.removeEventListener('beforeunload', warnLeave); void disconnect() })
</script>
<style scoped>
.serial-sheet { padding: 16px; border: 1px solid var(--el-border-color); border-radius: 8px; margin-bottom: 16px; }
.serial-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 200px), 1fr)); gap: 12px; margin-top: 16px; }
.serial-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 12px 0; }.serial-actions .el-button { margin: 0; min-height: 44px; }
.serial-console { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 160px; overflow: auto; }
</style>
