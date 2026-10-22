import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'

const shell = readFileSync(resolve(process.cwd(), '../static/topologies/editor-shell.html'), 'utf8')

type MessageListener = (event: { data: unknown; source?: unknown }) => void

async function initialize(libraryUrls: string[], canEdit = false) {
  const page = new DOMParser().parseFromString(shell, 'text/html')
  const script = page.querySelector('script')!.textContent!
  page.querySelector('script')!.remove()
  document.body.innerHTML = page.body.innerHTML
  const listeners: MessageListener[] = []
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
  run(fetchMeta, {
    addEventListener: (type: string, listener: MessageListener) => {
      if (type === 'message') listeners.push(listener)
    },
  }, { pathname: '/topologies/editor/0', search: '' })
  await flushPromises()
  expect(fetchMeta).toHaveBeenCalledOnce()
  return {
    frame: new URL(document.querySelector<HTMLIFrameElement>('#drawioFrame')!.src),
    listeners,
  }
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

afterEach(() => {
  document.body.innerHTML = ''
  localStorage.clear()
})

describe('topology editor standard icon libraries', () => {
  it.each([false, true])('loads both fingerprinted libraries for canEdit=%s', async canEdit => {
    const urls = [
      'https://itsm.example.test/static/stencils/fengong-network.drawio.xml?v=a123',
      'https://itsm.example.test/static/stencils/network-security.drawio.xml?v=b456',
    ]
    const { frame } = await initialize(urls, canEdit)
    expect(libraryRequests(frame)).toEqual(urls)
    expect(frame.searchParams.get('embed')).toBe('1')
    expect(frame.searchParams.get('configure')).toBe('1')
    expect(document.getElementById('btnSave')!.style.display).toBe(canEdit ? '' : 'none')
  })

  it('preserves an internal host, port and encoded characters inside each URL', async () => {
    const urls = ['http://127.0.0.1:5098/static/stencils/网络 图标.drawio.xml?v=abc&name=a;b#part']
    const { frame } = await initialize(urls)
    expect(libraryRequests(frame)).toEqual(urls)
    expect(frame.searchParams.has('name')).toBe(false)
    expect(frame.hash).toBe('')
  })

  it('keeps the editor usable when no custom library is configured', async () => {
    const { frame } = await initialize([])
    expect(frame.searchParams.has('clibs')).toBe(false)
    expect(frame.pathname).toBe('/static/vendor/drawio/index.html')
  })

  it('configures device and cable font defaults through the draw.io handshake', async () => {
    const { listeners } = await initialize([])
    const iframe = document.querySelector<HTMLIFrameElement>('#drawioFrame')!
    const postMessage = vi.fn()
    Object.defineProperty(iframe, 'contentWindow', {
      value: { postMessage },
      configurable: true,
    })

    listeners.forEach(listener => listener({
      data: JSON.stringify({ event: 'configure' }),
    }))

    expect(postMessage).toHaveBeenCalledTimes(1)
    const payload = JSON.parse(postMessage.mock.calls[0][0])
    expect(payload.action).toBe('configure')
    expect(payload.config.defaultVertexStyle).toEqual({ fontSize: '14', align: 'left' })
    expect(payload.config.defaultEdgeStyle).toMatchObject({
      edgeStyle: 'orthogonalEdgeStyle',
      fontSize: '12',
    })
  })

  it('removes duplicate built-in library records from draw.io settings', async () => {
    const builtin = (name: string, version: string) =>
      `U${encodeURIComponent(`https://itsm.example.test/static/stencils/${name}?v=${version}`)}`
    localStorage.setItem('.drawio-config', JSON.stringify({
      customLibraries: [
        builtin('fengong-network.drawio.xml', 'old'),
        builtin('network-security.drawio.xml', 'old'),
        builtin('fengong-network.drawio.xml', 'new'),
        builtin('network-security.drawio.xml', 'new'),
        'Lmy-custom-library',
      ],
    }))
    const urls = [
      'https://itsm.example.test/static/stencils/fengong-network.drawio.xml?v=new',
      'https://itsm.example.test/static/stencils/network-security.drawio.xml?v=new',
    ]

    const { frame } = await initialize(urls)

    const config = JSON.parse(localStorage.getItem('.drawio-config')!)
    expect(config.customLibraries).toEqual(['Lmy-custom-library'])
    expect(libraryRequests(frame)).toEqual(urls)
  })
})
