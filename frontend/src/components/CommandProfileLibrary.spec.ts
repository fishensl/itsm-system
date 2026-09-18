import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import CommandProfileLibrary from './CommandProfileLibrary.vue'
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ hasPerm: () => false }) }))
vi.mock('@/api/commandProfiles', () => ({
  fetchCommandProfiles: vi.fn(async () => ({
    fields: [], categories: { config: '配置' }, items: [{
      id: 7, name: '已验证模板', vendor: '测试', model: 'S1', firmware: 'F1', published: true, disabled: false,
      commands: [{ category: 'config', label: '运行配置', command: 'show running-config', subtype: 'running' }],
    }],
  })), createCommandProfile: vi.fn(), publishCommandProfile: vi.fn(),
}))

describe('command profile selection', () => {
  it('requires explicit model confirmation and retains the chosen profile version', async () => {
    const wrapper = mount(CommandProfileLibrary, { props: { busy: false }, global: { stubs: {
      'el-button': { template: '<button><slot /></button>' },
      'el-select': { props: ['modelValue'], emits: ['update:modelValue'], template: '<select @change="$emit(\'update:modelValue\', Number($event.target.value))"><option /><slot /></select>' },
      'el-option': { props: ['label', 'value'], template: '<option :value="value">{{ label }}</option>' },
      'el-checkbox': { props: ['modelValue'], emits: ['update:modelValue'], template: '<input type="checkbox" :checked="modelValue" @change="$emit(\'update:modelValue\', $event.target.checked)" />' },
      'el-dialog': true, 'el-form': true, 'el-form-item': true, 'el-input': true, 'el-alert': true,
    } } })
    await wrapper.find('button').trigger('click'); await flushPromises()
    await wrapper.find('select').setValue('7')
    const choose = () => wrapper.findAll('button').find(b => b.text() === '使用此条')!
    expect(choose().attributes('disabled')).toBeDefined()
    await wrapper.find('input[type=checkbox]').setValue(true)
    await choose().trigger('click')
    expect((wrapper.emitted('choose')![0][0] as { id: number }).id).toBe(7)
    await wrapper.setProps({ busy: true })
    expect(choose().attributes('disabled')).toBeDefined()
  })
})
