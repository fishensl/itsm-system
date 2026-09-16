import { nextTick, onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue'
import * as echarts from 'echarts/core'
import { useUiStore } from '@/stores/ui'

export type EChartsOption = Record<string, unknown>

/**
 * ECharts 生命周期封装：按需初始化、数据/主题变化重绘、容器尺寸变化自适应、卸载销毁。
 *
 * - 容器由 `v-if` 延迟渲染时，容器出现后会自动初始化并挂载 ResizeObserver；
 * - 主题切换（含跟随系统）时用 notMerge 重绘，避免暗色 token 残留；
 * - 各页面仍需自行 `echarts.use([...])` 注册所需图表与组件。
 */
export function useEcharts(
  container: Ref<HTMLElement | undefined | null>,
  option: () => EChartsOption,
  opts: { show?: () => boolean } = {},
) {
  const ui = useUiStore()
  const instance = ref<echarts.ECharts | null>(null)
  let observer: ResizeObserver | null = null

  function render() {
    const el = container.value
    if (!el) return
    if (opts.show && !opts.show()) return
    if (!instance.value) {
      instance.value = echarts.init(el)
    }
    instance.value.setOption(option(), true)
  }

  function resize() {
    instance.value?.resize()
  }

  function attachObserver() {
    observer?.disconnect()
    observer = null
    const el = container.value
    if (el && typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(() => resize())
      observer.observe(el)
    }
  }

  // 容器挂载/被 v-if 延迟渲染由 watch 统一触发初始化与观察；
  // onMounted 仅兜底已有容器（watch 会在同一渲染周期内跟进）。
  onMounted(() => {
    attachObserver()
  })

  watch(container, () => {
    nextTick(() => {
      attachObserver()
      render()
    })
  })
  watch(option, () => render(), { deep: true })
  watch(() => ui.effectiveTheme, () => render())

  onBeforeUnmount(() => {
    observer?.disconnect()
    observer = null
    instance.value?.dispose()
    instance.value = null
  })

  return { instance, render, resize }
}
