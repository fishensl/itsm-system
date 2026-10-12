import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'

const shell = readFileSync(resolve(process.cwd(), '../static/topologies/editor-shell.html'), 'utf8')

async function initialize(libraryUrls: string[], canEdit = false) {
  const page = new DOMParser().parseFromString(shell, 'text/html')
  const script = page.querySelector('script')!.textContent!
  page.querySelector('script')!.remove()
  document.body.innerHTML = page.body.innerHTML
  const fetchMeta = vi.fn().mockResolvedValue({
    json: async () => ({
      ok: true,
      diagram_id: 0,
      customers: [],
      regions: [],
      // Same protocol as editor-meta: each U-prefixed URL is already encoded.
      clibs: libraryUrls.map(url => `U${encodeURIComponent(url)}`).join(';'),
      can_add: canEdit,
      can_edit: canEdit,
    }),
  })
  const run = new Function('fetch', 'window', 'location', script)
  run(fetchMeta, { addEventListener: vi.fn() }, { pathname: '/topologies/editor/0', search: '' })
  await flushPromises()
  expect(fetchMeta).toHaveBeenCalledOnce()
  return new URL(document.querySelector<HTMLIFrameElement>('#drawioFrame')!.src)
}

// draw.io's bootstrap reads raw query values; restoreLibraries splits on literal
// semicolons before decoding each U-prefixed URL. URLSearchParams.get would hide
// the extra encoding that caused the actual editor to lose these libraries.
function libraryRequests(frameUrl: URL) {
  const raw = frameUrl.search.slice(1).split('&').find(item => item.startsWith('clibs='))
  return raw ? raw.slice('clibs='.length).split(';').map(id => {
    expect(id.startsWith('U')).toBe(true)
    return decodeURIComponent(id.slice(1))
  }) : []
}

afterEach(() => { document.body.innerHTML = '' })

describe('topology editor standard icon libraries', () => {
  it.each([false, true])('loads both fingerprinted libraries for canEdit=%s', async canEdit => {
    const urls = [
      'https://itsm.example.test/static/stencils/fengong-network.drawio.xml?v=a123',
      'https://itsm.example.test/static/stencils/network-security.drawio.xml?v=b456',
    ]
    const frame = await initialize(urls, canEdit)
    expect(libraryRequests(frame)).toEqual(urls)
    expect(frame.searchParams.get('embed')).toBe('1')
    expect(document.getElementById('btnSave')!.style.display).toBe(canEdit ? '' : 'none')
  })

  it('preserves an internal host, port and encoded characters inside each URL', async () => {
    const urls = ['http://127.0.0.1:5098/static/stencils/网络 图标.drawio.xml?v=abc&name=a;b#part']
    const frame = await initialize(urls)
    expect(libraryRequests(frame)).toEqual(urls)
    expect(frame.searchParams.has('name')).toBe(false)
    expect(frame.hash).toBe('')
  })

  it('keeps the editor usable when no custom library is configured', async () => {
    const frame = await initialize([])
    expect(frame.searchParams.has('clibs')).toBe(false)
    expect(frame.pathname).toBe('/static/vendor/drawio/index.html')
  })
})
