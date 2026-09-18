import type { AxiosProgressEvent } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/utils/request', () => ({ default: vi.fn() }))

import request from '@/utils/request'
import { uploadTaskReport, removeTaskDraftFile, adoptTaskContribution } from '@/api/inspections'


describe('inspection material upload', () => {
  beforeEach(() => {
    vi.mocked(request).mockReset()
    vi.mocked(request).mockResolvedValue({} as never)
  })

  it('uses a dedicated long timeout and reports upload progress', async () => {
    const progress = vi.fn()
    await uploadTaskReport(7, new FormData(), progress)

    const config = vi.mocked(request).mock.calls[0][0]
    expect(config.timeout).toBe(1_800_000)
    config.onUploadProgress?.({ loaded: 50, total: 100 } as AxiosProgressEvent)
    expect(progress).toHaveBeenCalledWith(50)
  })

  it('removes a draft reference with its expected revision through the shared client', async () => {
    await removeTaskDraftFile(7, 'opaque-file-id', 3)
    expect(request).toHaveBeenCalledWith({
      url: '/api/inspections/task/7/material-draft/files/opaque-file-id',
      method: 'DELETE', data: { expected_version: 3 },
    })
  })

  it('adopts only a server reference with both revisions and no client file path', async () => {
    await adoptTaskContribution(7, { user_id: 8, version: 3, author: '成员', files: [] }, 'reference', 2)
    expect(request).toHaveBeenCalledWith({ url: '/api/inspections/task/7/material-contributions', method: 'POST',
      data: { source_user_id: 8, source_version: 3, file_id: 'reference', expected_version: 2 } })
  })
})
