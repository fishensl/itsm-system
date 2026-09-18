import request from '@/utils/request'
export type CaptureCategoryCode = 'config' | 'inspection_status' | 'routing' | 'interface_status'
export interface ProfileCommand { category: CaptureCategoryCode; label: string; command: string; subtype: string }
export interface CommandProfile {
  id: number; parent_id: number | null; name: string; vendor: string; model: string; firmware: string
  manual_source: string; validation_note: string; baud_rate: number; encoding: string
  commands: ProfileCommand[]; published: boolean; disabled: boolean
}
export interface ProfileTextField { key: 'name' | 'vendor' | 'model' | 'firmware' | 'manual_source' | 'validation_note'; label: string; max: number }
export function fetchCommandProfiles() {
  return request<{ items: CommandProfile[]; categories: Record<CaptureCategoryCode, string>; fields: ProfileTextField[] }>({ url: '/api/inspections/command-profiles' })
}
export function createCommandProfile(data: Partial<CommandProfile>) {
  return request<CommandProfile>({ url: '/api/inspections/command-profiles', method: 'POST', data })
}
export function publishCommandProfile(id: number, action: 'publish' | 'disable') {
  return request<CommandProfile>({ url: `/api/inspections/command-profiles/${id}/${action}`, method: 'POST' })
}
