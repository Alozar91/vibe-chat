/** Телефон в профиле (§20): номер используется только для входа (обратный
 * flash-call Plusofon), поиск по нему не выполняется. Привязка: verify →
 * позвонить на показанный номер → poll статуса → bind. Видимость номера
 * управляется пользователем (hidden по умолчанию); номер виден только себе.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { CheckCircle2, LoaderCircle, PhoneOff, Phone } from 'lucide-react'
import { usersApi } from '@/api/client'
import { formatRuPhone, normalizeRuPhoneDigits } from '@/lib/format'
import type { Me, PhoneVerifyStart, PhoneVerifyStatus } from '@/api/types'

const inputCls =
  'w-full rounded-lg border border-border bg-panel-2 px-3 py-2 text-sm outline-none focus:border-accent'

function normalizePhone(v: string): string {
  // мягкая клиентская нормализация; канон — на бэкенде
  const digits = v.replace(/[^\d]/g, '')
  if (digits.length === 11 && digits[0] === '8') return '7' + digits.slice(1)
  if (digits.length === 10) return '7' + digits
  return digits
}

export function PhoneAuthSection() {
  const me = useQuery({ queryKey: ['me'], queryFn: usersApi.me })
  const queryClient = useQueryClient()
  const onMe = (m: Me) => {
    queryClient.setQueryData(['me'], m)
    void queryClient.invalidateQueries({ queryKey: ['me'] })
  }

  const [phoneInput, setPhoneInput] = useState('')
  const [verify, setVerify] = useState<PhoneVerifyStart | null>(null)
  const [status, setStatus] = useState<PhoneVerifyStatus | null>(null)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const stopPolling = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current)
      pollRef.current = null
    }
  }

  const start = useMutation({
    mutationFn: () => usersApi.startPhoneVerify(normalizePhone(phoneInput)),
    onSuccess: (s) => {
      setVerify(s)
      setStatus(null)
    },
  })

  const bind = useMutation({
    mutationFn: (verificationId: string) => usersApi.bindPhone(verificationId),
    onSuccess: (m) => {
      stopPolling()
      setVerify(null)
      setStatus(null)
      onMe(m)
    },
  })

  const unbind = useMutation({
    mutationFn: () => usersApi.unbindPhone(),
    onSuccess: (m) => onMe(m),
  })

  const setVisibility = useMutation({
    mutationFn: (phone_visibility: Me['phone_visibility']) => usersApi.updateMe({ phone_visibility }),
    onSuccess: (m) => onMe(m),
  })

  // poll статуса каждые 3 с, пока проверка активна
  useEffect(() => {
    if (!verify) return
    let cancelled = false
    const tick = async () => {
      try {
        const st = await usersApi.getPhoneVerify(verify.verification_id)
        if (cancelled) return
        setStatus(st)
        if (st.status === 'verified') void bind.mutateAsync(verify.verification_id)
        if (st.status === 'expired' || st.ttl_left <= 0) {
          stopPolling()
          setVerify(null)
        }
      } catch {
        // сеть/таймаут — попробуем на следующем тике
      }
    }
    void tick()
    pollRef.current = setInterval(tick, 3000)
    return () => {
      cancelled = true
      stopPolling()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [verify?.verification_id])

  useEffect(() => () => stopPolling(), [])

  const m = me.data
  const bound = Boolean(m?.phone)

  return (
    <section className="mb-8 max-w-md">
      <h2 className="mb-3 text-sm font-semibold text-muted">Телефон (вход по звонку)</h2>
      <div className="flex flex-col gap-3 rounded-xl border border-border bg-panel p-4">
        {bound ? (
          <>
            <div className="text-sm">
              <span className="text-muted">Номер:</span>{' '}
              <span className="font-medium">{m?.phone ? formatRuPhone(m.phone) : ''}</span>
              <span className="ml-2 inline-flex items-center gap-1 text-emerald-400">
                <CheckCircle2 className="size-4" /> подтверждён
              </span>
            </div>
            <label className="text-xs text-muted">
              Кому показывать номер
              <select
                value={m?.phone_visibility ?? 'hidden'}
                onChange={(e) => setVisibility.mutate(e.target.value as Me['phone_visibility'])}
                className={`${inputCls} mt-1`}
              >
                <option value="hidden">Никому (только я)</option>
                <option value="visible">Всем пользователям</option>
              </select>
            </label>
            <button
              onClick={() => {
                if (confirm('Отвязать номер? Вход по телефону перестанет работать.'))
                  unbind.mutate()
              }}
              disabled={unbind.isPending}
              className="flex items-center justify-center gap-2 rounded-lg border border-border py-2 text-sm text-red-400 hover:border-red-400"
            >
              <PhoneOff className="size-4" />
              {unbind.isPending ? 'Отвязка…' : 'Отвязать номер'}
            </button>
          </>
        ) : verify ? (
          <>
            <div className="text-sm">
              Позвоните с номера <b>{phoneInput}</b> на номер и сбросьте после первого гудка:
            </div>
            <div className="text-center text-2xl font-semibold tracking-wide">{verify.call_number}</div>
            <div className="flex items-center justify-center gap-2 text-sm text-muted">
              <LoaderCircle className="size-4 animate-spin" />
              Ожидаем звонок… {status ? `${status.ttl_left} с` : ''}
            </div>
            <button
              onClick={() => {
                stopPolling()
                setVerify(null)
              }}
              className="rounded-lg border border-border py-2 text-sm text-muted hover:border-accent hover:text-text"
            >
              Отмена
            </button>
          </>
        ) : (
          <>
            <label className="text-xs text-muted">
              Номер телефона
              <input
                type="tel"
                inputMode="tel"
                placeholder="+7 999 000-00-00"
                value={formatRuPhone(phoneInput)}
                onChange={(e) => setPhoneInput(normalizeRuPhoneDigits(e.target.value))}
                className={`${inputCls} mt-1`}
              />
            </label>
            <button
              onClick={() => start.mutate()}
              disabled={start.isPending || normalizePhone(phoneInput).length < 11}
              className="flex items-center justify-center gap-2 rounded-lg bg-accent py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-40"
            >
              <Phone className="size-4" />
              {start.isPending ? 'Запуск…' : 'Привязать через звонок'}
            </button>
          </>
        )}
        {(start.isError || bind.isError || unbind.isError || setVisibility.isError) && (
          <div className="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">
            Ошибка: {String((start.error ?? bind.error ?? unbind.error ?? setVisibility.error as Error)?.message)}
          </div>
        )}
        <div className="text-[11px] text-muted/70">
          Номер виден только вам (если не включите показ). Поиск пользователей — по @username.
        </div>
      </div>
    </section>
  )
}
