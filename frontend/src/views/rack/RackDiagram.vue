<template>
  <div class="diagram-tools">
    <el-input v-model="search" size="small" clearable placeholder="名称 / IP / U 位定位" aria-label="机柜设备定位" @keyup.enter="locate" />
    <el-button size="small" :aria-pressed="expanded" @click="expanded = !expanded">{{ expanded ? '整柜' : '放大' }}</el-button>
  </div>
  <div class="diagram-status">{{ search.trim() ? `匹配 ${visible.filter(matches).length} 台设备` : `${totalU}U · ${expanded ? '放大查看，可上下滚动' : '整柜显示，点击设备查看详情'}` }}</div>
  <div class="diagram-viewport" :class="{ expanded }">
  <div ref="diagram" class="rack-diagram" :class="{ compact: !expanded }" :style="{ gridTemplateRows: `repeat(${totalU}, minmax(0, 1fr))`, height: expanded ? `${totalU * 32}px` : '100%' }">
    <template v-for="u in totalU" :key="u">
      <span class="rack-scale" :style="{ gridRow: u }">{{ totalU - u + 1 }}U</span>
      <button v-if="!occupied.has(totalU-u+1)" class="rack-empty" :disabled="!canEdit" :style="{ gridRow: u }" :aria-label="`${totalU-u+1}U 空位上架`" @click="$emit('empty', totalU-u+1)">空</button>
    </template>
    <button v-for="device in visible" :key="device.id" class="rack-block"
      :class="{ inactive: device.is_in_use === false, match: search.trim() && matches(device) }"
      :data-install-id="device.id"
      :style="{ color: inactiveDeviceColor(device.is_in_use), gridRow: `${totalU-device.start_u-device.occupy_u+2} / span ${device.occupy_u}`, borderColor: color(device), backgroundColor: `color-mix(in srgb, ${color(device)} 25%, var(--el-bg-color))` }"
      :title="`${device.name} · ${device.start_u}–${device.start_u+device.occupy_u-1}U · ${device.model || ''} ${device.ip || ''}`"
      @click="selected = device; emit('select', device)">
      <strong>{{ device.is_in_use === false ? '停用 · ' : '' }}{{ device.name }}</strong><span v-if="device.occupy_u > 1">{{ device.device_type || '未分类' }} · {{ device.start_u }}–{{ device.start_u+device.occupy_u-1 }}U · {{ device.model }} {{ device.ip }}</span>
    </button>
  </div>
  </div>
  <el-dialog :model-value="!!selected" title="机柜设备" width="min(520px, 94vw)" @close="selected = null">
    <template v-if="selected"><p>{{ selected.name }}</p><p>{{ selected.brand }} {{ selected.model }} · {{ selected.ip }}</p><p>位置：{{ selected.start_u }}–{{ selected.start_u+selected.occupy_u-1 }}U · {{ selected.occupy_u }}U</p>
      <el-button v-if="canEdit" @click="$emit('adjust', selected); selected = null">调整位置</el-button>
    </template>
  </el-dialog>
</template>
<script setup lang="ts">
import { computed, ref, nextTick } from 'vue'
import { inactiveDeviceColor } from '@/utils/deviceName'
import type { RackInstall } from '@/api/rack'
const props = defineProps<{ totalU: number; devices: RackInstall[]; side: string; canEdit: boolean }>()
const emit = defineEmits<{ (e: 'adjust', device: RackInstall): void; (e: 'empty', u: number): void; (e: 'select', device: RackInstall): void }>()
const visible = computed(() => props.devices.filter(d => (d.install_side || '正面') === props.side))
// Color identifies an installation, not a device category. Include both sides
// and sort by immutable IDs so search, API ordering and side switches are stable.
const deviceColors = computed(() => new Map(
  [...props.devices].sort((a, b) => a.id - b.id).map((device, index) => [
    device.id, `hsl(${(210 + index * 137.508) % 360} 65% 58%)`,
  ]),
))
const occupied = computed(() => new Set(visible.value.flatMap(d => Array.from({ length: d.occupy_u }, (_, i) => d.start_u + i))))
const selected = ref<RackInstall | null>(null)
const expanded = ref(false)
const search = ref(''), diagram = ref<HTMLElement>()
function matches(device: RackInstall) {
  const value = search.value.trim().toLowerCase()
  const u = Number(value.replace(/u$/i, ''))
  return [device.name, device.ip, device.model, device.serial_number].some(v => v?.toLowerCase().includes(value)) || (u >= device.start_u && u < device.start_u + device.occupy_u)
}
async function focusDevice(device: RackInstall) {
  search.value = device.serial_number || device.name
  await nextTick()
  const block = diagram.value?.querySelector<HTMLButtonElement>(`[data-install-id="${device.id}"]`)
  block?.scrollIntoView({ block: 'center', behavior: 'smooth' }); block?.focus({ preventScroll: true })
}
defineExpose({ focusDevice })
function locate() { const block = diagram.value?.querySelector<HTMLButtonElement>('.match'); block?.scrollIntoView({ block: 'center', behavior: 'smooth' }); block?.focus({ preventScroll: true }) }
function color(device: RackInstall) {
  return deviceColors.value.get(device.id)
}
</script>
<style scoped>
.diagram-tools { display: flex; gap: 6px; margin-top: 6px; min-width: 0; }
.diagram-tools .el-input { min-width: 0; flex: 1; }
.diagram-status { font-size: 11px; color: var(--el-text-color-secondary); line-height: 18px; flex-shrink: 0; }
.diagram-viewport { flex: 1; min-height: 0; overflow: hidden; }
.diagram-viewport.expanded { overflow-y: auto; }
.rack-diagram { display: grid; grid-template-columns: 42px minmax(0, 1fr); isolation: isolate; }
.rack-scale { grid-column: 1; font-size: 12px; display: flex; align-items: center; }
.rack-empty { grid-column: 2; border: 1px solid var(--el-border-color-lighter); color: var(--el-text-color-secondary); background: var(--el-fill-color-light); cursor: pointer; }
.rack-block { grid-column: 2; z-index: 1; margin: 1px 0; border: 2px solid; border-left-width: 7px; border-radius: 4px; padding: 2px 8px; background: var(--el-bg-color); color: var(--el-text-color-primary); display: flex; flex-direction: column; justify-content: center; text-align: left; min-height: 0; overflow: hidden; cursor: pointer; }
.rack-block strong, .rack-block span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.rack-block span { font-size: 12px; }.rack-block:focus-visible { outline: 3px solid var(--el-color-primary); }.inactive { opacity: .6; border-style: dashed; }
.rack-block.match { outline: 3px solid var(--el-color-warning); outline-offset: -3px; }
.compact .rack-scale { font-size: 10px; line-height: 1; overflow: hidden; }
.compact .rack-empty { font-size: 0; min-height: 0; padding: 0; }
.compact .rack-block { padding: 0 5px; border-width: 1px; border-left-width: 5px; margin: 0; border-radius: 2px; }
.compact .rack-block strong { font-size: 11px; line-height: 1; flex-shrink: 0; }
.compact .rack-block span { display: none; }
</style>
