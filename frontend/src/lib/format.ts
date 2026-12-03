/** Утилиты отображения (время — §6 «Время и часовые пояса», аватары, реакции). */

import type { Message, User } from '@/api/types'

export const EMOJI: Record<string, string> = {
  thumbs_up: '👍',
  heart: '❤️',
  laugh: '😂',
  fire: '🔥',
  check: '✅',
}

export const EMOJI_ORDER = ['thumbs_up', 'heart', 'laugh', 'fire', 'check'] as const

export function fmtTime(iso: string, mode: User['time_display'], fixedTz: string | null): string {
  const d = new Date(iso)
  const opts: Intl.DateTimeFormatOptions = { hour: '2-digit', minute: '2-digit' }
  switch (mode) {
    case 'utc':
      return d.toLocaleTimeString(undefined, { ...opts, timeZone: 'UTC' }) + ' UTC'
    case 'as_sent':
      return d.toLocaleTimeString(undefined, { ...opts, timeZone: fixedTz ?? undefined })
    case 'fixed':
      return d.toLocaleTimeString(undefined, { ...opts, timeZone: fixedTz ?? undefined })
    default:
      return d.toLocaleTimeString(undefined, opts)
  }
}

export function fmtDateTime(iso: string, mode: User['time_display'], fixedTz: string | null): string {
  const d = new Date(iso)
  const now = new Date()
  const sameDay = d.toDateString() === now.toDateString()
  const time = fmtTime(iso, mode, fixedTz)
  if (sameDay) return time
  const date = d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
  return `${date} ${time}`
}

export function userLabel(u: User | undefined | null): string {
  if (!u) return 'Неизвестно'
  const full = [u.first_name, u.last_name].filter(Boolean).join(' ').trim()
  return full || u.display_name || u.username
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/)
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase()
  return name.slice(0, 2).toUpperCase()
}

export function chatTitle(
  chat: { type: string; title: string | null; members?: { user?: User; user_id: string }[] },
  meId: string,
): string {
  if (chat.type === 'group') return chat.title ?? 'Группа'
  const other = chat.members?.find((m) => m.user_id !== meId)?.user
  return other ? userLabel(other) : 'Личный чат'
}

export function messagePreview(m: Message | null | undefined): string {
  if (!m) return ''
  if (m.deleted_at) return 'Сообщение удалено'
  if (m.type === 'system') return m.text ?? ''
  const att = m.attachments[0]
  const prefix = att ? (att.kind === 'image' ? '🖼 ' : att.kind === 'video' ? '🎬 ' : '📎 ') : ''
  return prefix + (m.text ?? (att ? att.name ?? 'Вложение' : ''))
}

/** IANA-пояс браузера для messages.timezone (§6). */
export function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone
  } catch {
    return 'UTC'
  }
}

/** Прогрессивная маска российского номера: «+7 (999) 123-45-67».
 * Принимает что угодно (в т.ч. 8-…, 10 цифр); хвост короче полного формата —
 * промежуточное состояние при вводе. Пусто → "". */
export function formatRuPhone(raw: string): string {
  let d = (raw || '').replace(/\D/g, '')
  if (d.startsWith('8')) d = '7' + d.slice(1)
  if (d.length === 10) d = '7' + d
  d = d.slice(0, 11)
  if (!d) return ''
  let out = '+7'
  if (d.length > 1) out += ` (${d.slice(1, 4)}`
  if (d.length >= 4) out += ')'
  if (d.length > 4) out += ` ${d.slice(4, 7)}`
  if (d.length > 7) out += `-${d.slice(7, 9)}`
  if (d.length > 9) out += `-${d.slice(9, 11)}`
  return out
}

/** Цифры для отправки на бэкенд (канон 7XXXXXXXXXX): 8→7, 10 → 7-префикс. */
export function normalizeRuPhoneDigits(raw: string): string {
  let d = (raw || '').replace(/\D/g, '')
  if (d.startsWith('8')) d = '7' + d.slice(1)
  if (d.length === 10) d = '7' + d
  return d.slice(0, 11)
}
