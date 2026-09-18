import { describe, expect, it } from 'vitest'
import { captureFilename, SerialCapture, validateReadCommand, type SerialConnection } from './serialCapture'

describe('serial capture', () => {
  it('rejects multiple commands and configuration commands', () => {
    for (const command of ['configure terminal', 'show version\nreload', 'display version; reboot', 'show run | redirect flash:x', '\x1bshow version']) {
      expect(() => validateReadCommand(command)).toThrow()
    }
    expect(validateReadCommand('show version')).toBe('show version')
  })
  it('keeps categories and incomplete status in portable filenames', () => {
    const name = captureFilename('核心/路由器', '路由', false, new Date('2026-09-18T00:00:00Z'), '12345678-1234-1234-1234-123456789012')
    expect(name).toContain('路由_未关联客户_核心_路由器_')
    expect(name).toContain('20260918-080000_v01_')
    expect(name.endsWith('_未完成.txt')).toBe(true)
    expect(name).not.toMatch(/[\\/:]/)
  })
  it('streams split UTF8 and releases locks before closing', async () => {
    let received = ''
    const bytes = new TextEncoder().encode('设备')
    const readable = new ReadableStream<Uint8Array>({ start(c) { c.enqueue(bytes.slice(0, 2)); c.enqueue(bytes.slice(2)) } })
    const writable = new WritableStream<Uint8Array>()
    let closed = false
    const port: SerialConnection = { readable, writable, async open() {}, async close() { expect(readable.locked).toBe(false); expect(writable.locked).toBe(false); closed = true } }
    const capture = new SerialCapture(port, t => { received += t }, () => {})
    await capture.open(9600, 'utf-8')
    await capture.send('show version')
    await capture.close()
    expect(received).toBe('设备')
    expect(closed).toBe(true)
  })
})
