import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RackDiagram from './RackDiagram.vue'

describe('rack diagram', () => {
  it('distinguishes unclassified and same-type installations and preserves colors across ordering and sides', async () => {
    const devices = ['显示器', '电源时序器', '视频会议终端', '中控', '矩阵', '音频处理器', '功放', '控制主机']
      .map((name, i) => ({ id: i + 1, name, start_u: i + 1, occupy_u: 1,
        device_type: i < 4 ? '' : '音视频设备', install_side: i === 7 ? '背面' : '正面', is_in_use: i !== 6 }))
    const wrapper = mount(RackDiagram, {
      props: { totalU: 42, side: '正面', canEdit: false, devices: devices as never },
      global: { stubs: { 'el-dialog': true, 'el-input': true, 'el-button': true } },
    })
    const colors = () => Object.fromEntries(wrapper.findAll('.rack-block').map(b => [
      b.attributes('data-install-id'), (b.element as HTMLElement).style.borderColor,
    ]))
    const before = colors()
    expect(Object.values(before).every(Boolean)).toBe(true)
    expect(new Set(Object.values(before)).size).toBe(7)
    expect(wrapper.find('[data-install-id="7"]').classes()).toContain('inactive')
    expect(wrapper.find('[data-install-id="7"]').text()).toContain('停用')
    await wrapper.setProps({ devices: [...devices].reverse() as never })
    expect(colors()).toEqual(before)
    await wrapper.setProps({ side: '背面' })
    expect(Object.values(before)).not.toContain(Object.values(colors())[0])
    await wrapper.setProps({ side: '正面' })
    expect(colors()).toEqual(before)
  })
  it('fits all 42 units by default and magnifies inside its viewport without losing selection', async () => {
    const wrapper = mount(RackDiagram, {
      props: { totalU: 42, side: '正面', canEdit: true, devices: [
        { id: 7, name: '底部设备', start_u: 1, occupy_u: 2, install_side: '正面' },
      ] as never },
      global: { stubs: { 'el-dialog': true, 'el-input': true,
        'el-button': { template: '<button><slot /></button>' } } },
    })
    expect(wrapper.findAll('.rack-scale')).toHaveLength(42)
    expect(wrapper.find('.rack-diagram').attributes('style')).toContain('height: 100%')
    expect(wrapper.find('.rack-block').attributes('style')).toContain('41 / span 2')
    await wrapper.find('.diagram-tools button').trigger('click')
    expect(wrapper.find('.diagram-viewport').classes()).toContain('expanded')
    expect(wrapper.find('.rack-diagram').attributes('style')).toContain('1344px')
    await wrapper.find('.rack-block').trigger('click')
    expect(wrapper.emitted('select')?.[0]?.[0]).toMatchObject({ id: 7 })
    await wrapper.find('.diagram-tools button').trigger('click')
    expect(wrapper.find('.diagram-viewport').classes()).not.toContain('expanded')
    expect(wrapper.find('.rack-diagram').attributes('style')).toContain('height: 100%')
  })
  it('renders a multi-U device as one block and leaves only genuine empty positions', async () => {
    const wrapper = mount(RackDiagram, {
      props: { totalU: 12, side: '正面', canEdit: false, devices: [
        { id: 1, name: '核心交换机', start_u: 9, occupy_u: 4, install_side: '正面' },
        { id: 2, name: '背面设备', start_u: 1, occupy_u: 2, install_side: '背面' },
      ] as never },
      global: { stubs: { 'el-dialog': { template: '<section><slot /></section>' }, 'el-button': true, 'el-input': true } },
    })
    expect(wrapper.findAll('.rack-block')).toHaveLength(1)
    expect(wrapper.find('.rack-block').attributes('style')).toContain('1 / span 4')
    expect(wrapper.findAll('.rack-empty')).toHaveLength(8)
    await wrapper.find('.rack-block').trigger('click')
    expect(wrapper.text()).toContain('位置：9–12U')
    expect(wrapper.emitted('adjust')).toBeUndefined()
    expect(wrapper.findAll('.rack-empty').every(b => b.attributes('disabled') !== undefined)).toBe(true)
  })
})
