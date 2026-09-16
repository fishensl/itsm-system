import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, ref, type Ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => ({
  init: vi.fn(),
  setOption: vi.fn(),
  resize: vi.fn(),
  dispose: vi.fn(),
}))

vi.mock('echarts/core', () => ({
  init: (...args: unknown[]) => {
    mocks.init(...args)
    return { setOption: mocks.setOption, resize: mocks.resize, dispose: mocks.dispose }
  },
}))

import { useEcharts } from '../useEcharts'
import { useUiStore } from '@/stores/ui'

interface ObserverStub {
  cb: () => void
  observe: ReturnType<typeof vi.fn>
  disconnect: ReturnType<typeof vi.fn>
}
const observers: ObserverStub[] = []
class ResizeObserverStub {
  cb: () => void
  observe = vi.fn()
  disconnect = vi.fn()
  constructor(cb: () => void) {
    this.cb = cb
    observers.push(this)
  }
}
vi.stubGlobal('ResizeObserver', ResizeObserverStub)

let option: Ref<Record<string, unknown>>
let visible: Ref<boolean>

function mountChart() {
  option = ref({ series: [] })
  visible = ref(true)
  const Comp = defineComponent({
    setup() {
      const el = ref<HTMLElement | null>(null)
      useEcharts(el, () => option.value, { show: () => visible.value })
      return () => (visible.value
        ? h('div', { ref: (value: unknown) => { el.value = value as HTMLElement } })
        : null)
    },
  })
  const pinia = createPinia()
  setActivePinia(pinia)
  return mount(Comp, { global: { plugins: [pinia] } })
}

describe('useEcharts', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    observers.length = 0
  })

  it('初始化并响应数据与主题变化', async () => {
    const wrapper = mountChart()
    await flushPromises()
    expect(mocks.init).toHaveBeenCalledTimes(1)
    expect(mocks.setOption).toHaveBeenCalledTimes(1)

    option.value = { series: [{ data: [1] }] }
    await flushPromises()
    expect(mocks.setOption).toHaveBeenCalledTimes(2)

    useUiStore().setTheme('dark')
    await flushPromises()
    expect(mocks.setOption).toHaveBeenCalledTimes(3)
    wrapper.unmount()
  })

  it('容器隐藏时不初始化，出现后补渲染', async () => {
    const wrapper = mountChart()
    await flushPromises()
    visible.value = false
    await flushPromises()
    option.value = { series: [{ data: [2] }] }
    await flushPromises()
    expect(mocks.init).toHaveBeenCalledTimes(1)

    visible.value = true
    await flushPromises()
    expect(mocks.setOption).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('容器尺寸变化时自适应', async () => {
    const wrapper = mountChart()
    await flushPromises()
    observers[0].cb()
    expect(mocks.resize).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('卸载时销毁实例并断开观察', async () => {
    const wrapper = mountChart()
    await flushPromises()
    wrapper.unmount()
    expect(mocks.dispose).toHaveBeenCalledTimes(1)
    expect(observers[0].disconnect).toHaveBeenCalled()
  })
})
