export const captureCategories = ['配置', '状态巡检', '路由', '接口状态'] as const
export type CaptureCategory = typeof captureCategories[number]

// The pilot accepts one read command at a time; it is not a terminal or a configuration editor.
export function validateReadCommand(command: string): string {
  const value = command.trim()
  if (!/^(?:show|display) [a-zA-Z0-9][a-zA-Z0-9 .:/_-]{0,180}$/.test(value)) {
    throw new Error('仅支持单条 show / display 查询命令，不支持换行、管道或命令连接符')
  }
  if (/\b(tech|technical|diagnostic|debug|reset|clear|save|redirect)\b/i.test(value)) {
    throw new Error('不支持无界诊断、调试或可能改变设备状态的命令')
  }
  return value
}

export function captureFilename(device: string, category: CaptureCategory, completed: boolean, now = new Date(), id = crypto.randomUUID(), context?: { customer: string; task: string; subtype?: string }) {
  const clean = (value: string) => value.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').trim().slice(0, 60)
  const stamp = new Date(now.getTime() + 8 * 3600000).toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '-')
  const type = context?.subtype === 'running' ? '_运行配置' : context?.subtype === 'startup' ? '_启动配置' : ''
  return `${category}${type}_${clean(context?.customer || '') || '未关联客户'}_${clean(device) || '未命名设备'}_${clean(context?.task || '') || '未关联任务'}_${stamp}_v01_${id.slice(0, 8)}${completed ? '' : '_未完成'}.txt`
}

export interface SerialConnection {
  readable: ReadableStream<Uint8Array> | null
  writable: WritableStream<Uint8Array> | null
  open(options: { baudRate: number; dataBits: 8; stopBits: 1; parity: 'none'; flowControl: 'none' }): Promise<void>
  close(): Promise<void>
}
export interface SerialProvider { requestPort(): Promise<SerialConnection> }

export class SerialCapture {
  private reader?: ReadableStreamDefaultReader<Uint8Array>
  private reading?: Promise<void>
  private closing = false
  private writing = false
  constructor(private port: SerialConnection, private output: (text: string) => void, private ended: (error: string) => void) {}
  async open(baudRate: number, encoding: string) {
    const decoder = new TextDecoder(encoding)
    await this.port.open({ baudRate, dataBits: 8, stopBits: 1, parity: 'none', flowControl: 'none' })
    this.reading = this.read(decoder)
  }
  private async read(decoder: TextDecoder) {
    try {
      if (!this.port.readable) throw new Error('串口不可读')
      this.reader = this.port.readable.getReader()
      while (!this.closing) {
        const { value, done } = await this.reader.read()
        if (done) break
        if (value) this.output(decoder.decode(value, { stream: true }))
      }
      this.output(decoder.decode())
      if (!this.closing) this.ended('连接已中断，当前记录未完成')
    } catch (e) { if (!this.closing) this.ended((e as Error).message) }
    finally { this.reader?.releaseLock(); this.reader = undefined }
  }
  async send(command: string, paging = false) {
    if (this.writing || this.closing) throw new Error('串口正在处理，请稍后重试')
    const text = paging ? ' ' : `${validateReadCommand(command)}\r\n`
    if (!this.port.writable) throw new Error('串口不可写')
    this.writing = true
    const writer = this.port.writable.getWriter()
    try { await writer.write(new TextEncoder().encode(text)) }
    finally { writer.releaseLock(); this.writing = false }
  }
  async close() {
    this.closing = true
    await this.reader?.cancel()
    await this.reading
    await this.port.close()
  }
}
