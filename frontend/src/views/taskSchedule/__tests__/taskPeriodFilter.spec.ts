import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ElementPlus, { ElDropdown } from 'element-plus'
import TaskPeriodFilter from '../TaskPeriodFilter.vue'
import { currentTaskPeriod } from '../periods'

describe('task period dropdown controls', () => {
  const october = currentTaskPeriod(new Date('2026-10-08T00:00:00Z'))
  function mountFilter() {
    return mount(TaskPeriodFilter, { props: { modelValue: october }, global: { plugins: [ElementPlus] } })
  }
  it('shows three concrete labels and highlights only the selected period', async () => {
    const wrapper = mountFilter()
    const buttons = wrapper.findAll('.el-button-group > .el-button:first-child')
    expect(buttons.map(button => button.text())).toEqual(['2026年', '10月', '四季度'])
    expect(buttons.map(button => button.classes().includes('el-button--primary'))).toEqual([false, false, true])
    await buttons[0]!.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ ...october, mode: 'year' }])
    await buttons[1]!.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual([{ ...october, mode: 'month' }])
    wrapper.unmount()
  })
  it('year dropdown keeps the selected quarter and quarter dropdown changes the month context', async () => {
    const wrapper = mountFilter()
    const dropdowns = wrapper.findAllComponents(ElDropdown)
    dropdowns[0]!.vm.$emit('command', 2025)
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ ...october, year: 2025 }])
    await wrapper.setProps({ modelValue: { ...october, year: 2025 } })
    dropdowns[2]!.vm.$emit('command', 1)
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual([{ year: 2025, month: 1, quarter: 1, mode: 'quarter' }])
    wrapper.unmount()
  })
  it('allows switching back to the same selected month and all time', async () => {
    const wrapper = mountFilter()
    wrapper.findAllComponents(ElDropdown)[1]!.vm.$emit('command', 10)
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ ...october, mode: 'month' }])
    await wrapper.findAll('button').find(button => button.text() === '全部')!.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual([{ ...october, mode: 'all' }])
    wrapper.unmount()
  })
})
