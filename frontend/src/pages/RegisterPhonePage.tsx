/** Регистрация по номеру телефона (§20.8): аккаунт без пароля, единственный
 * способ входа — номер (обратный flash-call). Шаги:
 *   1) номер (+ инвайт-код из ссылки) → POST /auth/register/phone/start → звонок
 *   2) poll статуса (3 с) до verified
 *   3) POST /auth/register/phone/complete → аккаунт (username автогенерируется)
 *   4) автовход (§21.3) — POST /auth/phone/complete с той же verified-верификацией
 *      (§20.8 reuse) — второго звонка не будет; KC невидим
 */

import { useMutation } from '@tanstack/react-query'
import { CheckCircle2, LoaderCircle, Phone } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { registerPhoneComplete, registerPhoneStart, registerPhoneStatus } from '@/api/client'
import { formatRuPhone, normalizeRuPhoneDigits } from '@/lib/format'
import type { PhoneVerifyStatus } from '@/api/types'
import { useNavigate } from 'react-router-dom'
import { useSession } from '@/auth/session'

const inputCls =
  'w-full rounded-lg border border-border bg-panel-2 px-3 py-2 text-sm outline-none focus:border-accent'

function normalizePhone(v: string): string {
  const digits = v.replace(/[^\d]/g, '')
  if (digits.length === 11 && digits[0] === '8') return '7' + digits.slice(1)
  if (digits.length === 10) return '7' + digits
  return digits
}

type Step = 'form' | 'call' | 'done'

interface CreatedAccount {
  id: string
  username: string
  display_name: string
  phone: string
  verification_id: string
}

export function RegisterPhonePage() {
  const navigate = useNavigate()
  const loginPhone = useSession((s) => s.loginPhone)
  const [params] = useSearchParams()
  const urlCode = params.get('code') ?? ''
  const [inviteCode, setInviteCode] = useState(urlCode)
  const [phoneInput, setPhoneInput] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [step, setStep] = useState<Step>('form')
  const [, setStatus] = useState<PhoneVerifyStatus | null>(null)
  const [created, setCreated] = useState<CreatedAccount | null>(null)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const stopPolling = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current)
      pollRef.current = null
    }
  }

  const start = useMutation({
    mutationFn: () => registerPhoneStart(normalizePhone(phoneInput), inviteCode.trim() || undefined),
    onSuccess: () => setStep('call'),
  })

  const complete = useMutation({
    mutationFn: (verificationId: string) =>
      registerPhoneComplete(verificationId, displayName.trim() || undefined, inviteCode.trim() || undefined),
    onSuccess: (u) => {
      stopPolling()
      // verification_id сохраняем для автовхода (§21.3 reuse, §20.8)
      setCreated({ ...u, verification_id: complete.variables ?? '' })
      setStep('done')
    },
  })

  // poll статуса, пока идёт звонок (§20.3: verified приходит вебхуком)
  useEffect(() => {
    if (step !== 'call' || !start.data) return
    let cancelled = false
    const verificationId = start.data.verification_id
    const tick = async () => {
      try {
        const st = await registerPhoneStatus(verificationId)
        if (cancelled) return
        setStatus(st)
        if (st.status === 'verified') void complete.mutateAsync(verificationId)
        if (st.status === 'expired' || st.ttl_left <= 0) {
          stopPolling()
          setStep('form')
          start.reset()
        }
      } catch {
        // сеть — на следующем тике
      }
    }
    void tick()
    pollRef.current = setInterval(tick, 3000)
    return () => {
      cancelled = true
      stopPolling()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, start.data?.verification_id])

  useEffect(() => () => stopPolling(), [])

  const errorText = (): string => {
    const e = (start.error ?? complete.error) as { status?: number; message?: string } | null
    if (!e) return ''
    switch (e.status) {
      case 404:
        return 'Инвайт-код не найден'
      case 410:
        return 'Код больше не действует (истёк, исчерпан или отключён)'
      case 422:
        return 'Заполните поля (или регистрация по коду — код обязателен)'
      case 409:
        return 'Этот номер уже зарегистрирован'
      case 502:
        return 'Сервис регистрации недоступен, попробуйте позже'
      case 503:
        return 'Регистрация по телефону не настроена на сервере'
      default:
        return e.message ?? 'Ошибка'
    }
  }

  if (step === 'done' && created) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="w-[400px] rounded-xl border border-border bg-panel p-8 text-center">
          <CheckCircle2 className="mx-auto mb-3 size-10 text-emerald-400" />
          <h1 className="text-lg font-semibold">Аккаунт создан</h1>
          <p className="mt-2 text-sm text-muted">
            Ваш логин: <span className="font-medium text-text">{created.username}</span>
            <br />
            Вход — по номеру {formatRuPhone(created.phone)}; логин и пароль можно задать в настройках.
          </p>
          <button
            onClick={() => {
              if (created?.verification_id) {
                void loginPhone(created.verification_id)
                  .then(() => navigate('/', { replace: true }))
                  .catch(() => {
                    // reuse-окно истекло — вход по номеру со звонком
                    navigate('/login-phone')
                  })
              }
            }}
            className="mt-5 flex w-full items-center justify-center gap-2 rounded-lg bg-accent py-2 text-sm font-medium text-white hover:bg-accent-hover"
          >
            <Phone className="size-4" /> Войти в чат
          </button>
        </div>
      </div>
    )
  }

  if (step === 'call' && start.data) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="w-[400px] rounded-xl border border-border bg-panel p-8 text-center">
          <LoaderCircle className="mx-auto mb-3 size-8 animate-spin text-accent" />
          <h1 className="text-lg font-semibold">Позвоните на номер</h1>
          <p className="mt-2 text-2xl font-semibold tracking-wide">{start.data.call_number}</p>
          <p className="mt-3 text-sm text-muted">
            Звонок бесплатный, сброс после гудка. Ждём вашего звонка…
          </p>
          <button
            onClick={() => {
              stopPolling()
              setStep('form')
            }}
            className="mt-5 w-full rounded-lg border border-border py-2 text-sm text-muted hover:border-accent hover:text-text"
          >
            Назад
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="flex h-full items-center justify-center">
      <div className="w-[400px] rounded-xl border border-border bg-panel p-8">
        <h1 className="mb-1 text-lg font-semibold">Регистрация по номеру</h1>
        <p className="mb-5 text-sm text-muted">
          Пароль не нужен: вход — бесплатным звонком на 8-800. Логин и пароль можно задать позже в
          настройках.
        </p>
        {(start.error || complete.error) && (
          <div className="mb-4 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">{errorText()}</div>
        )}
        <div className="flex flex-col gap-3">
          <label className="text-xs text-muted">
            Номер телефона
            <input
              value={formatRuPhone(phoneInput)}
              onChange={(e) => setPhoneInput(normalizeRuPhoneDigits(e.target.value))}
              placeholder="+7 999 123-45-67"
              inputMode="tel"
              className={`mt-1 ${inputCls}`}
            />
          </label>
          <label className="text-xs text-muted">
            Отображаемое имя (можно потом)
            <input
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className={`mt-1 ${inputCls}`}
            />
          </label>
          <label className="text-xs text-muted">
            Инвайт-код {urlCode ? '(из ссылки)' : '(если есть)'}
            <input
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value)}
              className={`mt-1 ${inputCls}`}
            />
          </label>
          <button
            onClick={() => void start.mutate()}
            disabled={start.isPending || !phoneInput.trim()}
            className="flex items-center justify-center gap-2 rounded-lg bg-accent py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-50"
          >
            {start.isPending && <LoaderCircle className="size-4 animate-spin" />}
            Позвонить мне и создать аккаунт
          </button>
          <Link to="/login" className="text-center text-xs text-muted hover:text-text">
            У меня уже есть аккаунт
          </Link>
        </div>
      </div>
    </div>
  )
}
