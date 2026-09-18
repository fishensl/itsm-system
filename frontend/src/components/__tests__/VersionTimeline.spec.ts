import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('@/utils/request', () => ({ default: { get: vi.fn(), post: vi.fn() } }))
vi.mock('@/api/inspections', () => ({
  versionReportUrl: () => '/api/inspections/report/1',
  submissionAssetUrl: () => '/api/inspections/assets/1',
  fetchSubmissionAssetContent: vi.fn(),
  deleteSubmissionVersion: vi.fn(),
  deleteSubmissionAsset: vi.fn(),
}))
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { deleteSubmissionVersion } from '@/api/inspections'
import { useUserStore } from '@/stores/user'
import VersionTimeline from '../VersionTimeline.vue'

const deleteMock = vi.mocked(deleteSubmissionVersion)
const confirmMock = vi.mocked(ElMessageBox.confirm)

const stubs = {
  'el-timeline': { template: '<div><slot /></div>' },
  'el-timeline-item': { template: '<div><slot /></div>' },
  'el-tag': { template: '<span><slot /></span>' },
  'el-empty': true,
  'el-link': {
    emits: ['click'],
    template: '<a @click="$emit(\'click\')"><slot /></a>',
  },
  'el-icon': { template: '<i><slot /></i>' },
  'el-button': {
    emits: ['click'],
    template: '<button class="btn-stub" @click="$emit(\'click\')"><slot /></button>',
  },
  AdaptivePreviewDialog: true,
  FilePreview: true,
}

function makeVersion(reviewStatus: string) {
  return {
    id: 5, version_no: 1, report_file: true, report_name: '报告01.docx',
    content: {}, submitted_by_name: '张三', submitted_at: '2026-09-09 10:00',
    review_status: reviewStatus, assigned_reviewer_id: null,
    assigned_reviewer_name: '', reviewed_by_name: '', reviewed_at: '',
    review_comment: '', revision_requirements: '', checklist: {}, assets: [],
  }
}

function mountTimeline(reviewStatus: string, roles: string[], permissions: string[]) {
  const pinia = createPinia()
  setActivePinia(pinia)
  useUserStore().user = {
    id: 1, username: 'u', role: roles[0], roles, permissions,
  } as never
  return mount(VersionTimeline, {
    props: {
      versions: [makeVersion(reviewStatus)] as never,
      entityType: 'inspection',
    },
    global: { plugins: [pinia], stubs },
  })
}

function deleteButton(wrapper: ReturnType<typeof mountTimeline>) {
  return wrapper.findAll('button').find((btn) => btn.text() === '删除本轮')
}

describe('VersionTimeline 删除入口', () => {
  it('shows frozen material contributors separately from the submitter', async () => {
    const wrapper = mountTimeline('待审核', ['operator'], [])
    await wrapper.setProps({ versions: [{ ...makeVersion('待审核'), content: {
      material_sources: [{ author: '李四', category: '文本配置', name: '交换机配置' }],
    } }] as never })
    expect(wrapper.text()).toContain('资料贡献')
    expect(wrapper.text()).toContain('李四 · 文本配置：交换机配置')
  })
  beforeEach(() => {
    deleteMock.mockReset()
    confirmMock.mockReset()
  })

  it('管理员可删除任意轮次并触发刷新', async () => {
    deleteMock.mockResolvedValue({} as never)
    confirmMock.mockResolvedValue('confirm' as never)
    const wrapper = mountTimeline('已通过', ['admin'], [])
    const button = deleteButton(wrapper)
    expect(button).toBeTruthy()

    await button!.trigger('click')
    await flushPromises()
    expect(confirmMock).toHaveBeenCalled()
    expect(deleteMock).toHaveBeenCalledWith(5)
    expect(wrapper.emitted('deleted')).toHaveLength(1)
  })

  it('运维只能删除未通过轮次', () => {
    const approved = mountTimeline('已通过', ['operator'], ['report:delete'])
    expect(deleteButton(approved)).toBeUndefined()

    const pending = mountTimeline('待审核', ['operator'], ['report:delete'])
    expect(deleteButton(pending)).toBeTruthy()
  })

  it('无删除权限时不显示入口', () => {
    const wrapper = mountTimeline('待审核', ['viewer'], [])
    expect(deleteButton(wrapper)).toBeUndefined()
  })

  it('取消确认时不调用删除接口', async () => {
    confirmMock.mockRejectedValue(new Error('cancel') as never)
    const wrapper = mountTimeline('已通过', ['admin'], [])
    await deleteButton(wrapper)!.trigger('click')
    await flushPromises()
    expect(deleteMock).not.toHaveBeenCalled()
    expect(wrapper.emitted('deleted')).toBeUndefined()
  })
})
