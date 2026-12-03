/** Вход по номеру телефона (§21.3): внутри SPA, без Keycloak.
 * Номер → POST /auth/phone/start → экран «позвоните на 8-800…» (tel: ссылка)
 * → poll статуса (3 с) → verified → POST /auth/phone/complete → токены → /.
 * Реюз (§20.8): недавно верифицированный номер — вход без звонка.
 */

import { LoaderCircle, PhoneCall } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '@/api/client'
import { useSession } from '@/auth/session'
import { formatRuPhone, normalizeRuPhoneDigits } from '@/lib/format'
import { MessageSquare } from 'lucide-react'

interface PhoneStart {
  verification_id: string
  call_number: string
  ttl: number
  mock: boolean
  will_register: boolean
}

interface PhoneStatus {
  status: 'pending' | 'verified' | 'expired' | 'consumed'
  call_number: string
  ttl_left: number
}

const inputCls =
  'w-full rounded-lg border border-border bg-panel-2 px-3 py-2 text-sm outline-none focus:border-accent'

function normalizePhone(raw: string): string | null {
  const digits = raw.replace(/\D/g, '')
  if (digits.length === 11 && digits[0] === '8') return '7' + digits.slice(1)
  if (digits.length === 10) return '7' + digits
  if (digits.length === 11 && digits[0] === '7') return digits
  return null
}

export function LoginPhonePage() {
  const navigate = useNavigate()
  const loginPhone = useSession((s) => s.loginPhone)
  const [phone, setPhone] = useState('')
  const [step, setStep] = useState<'form' | 'call' | 'completing'>('form')
  const [info, setInfo] = useState<PhoneStart | null>(null)
  const [error, setError] = useState<string | null>(null)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      if (pollRef.current) clearInterval(pollRef.current)
    }
  }, [])

  const stopPoll = () => {
    if (pollRef.current) clearInterval(pollRef.current)
    pollRef.current = null
  }

  const complete = async (verificationId: string) => {
    setStep('completing')
    try {
      await loginPhone(verificationId)
      navigate('/', { replace: true })
    } catch {
      if (alive.current) {
        setError('Не удалось завершить вход — начните заново')
        setStep('form')
      }
    }
  }

  const startMutation = async () => {
    const normalized = normalizePhone(phone)
    if (!normalized) {
      setError('Введите номер: 11 цифр, начиная с 7')
      return
    }
    setError(null)
    try {
      const info = await api.post<PhoneStart>('/auth/phone/start', { phone: normalized })
      setInfo(info)
      setStep('call')
      pollRef.current = setInterval(async () => {
        try {
          const st = await api.get<PhoneStatus>(`/auth/phone/status/${info.verification_id}`)
          if (!alive.current) return
          if (st.status === 'verified') {
            stopPoll()
            await complete(info.verification_id)
          } else if (st.status !== 'pending') {
            stopPoll()
            setError('Время ожидания истекло — начните заново')
            setStep('form')
          }
        } catch {
          /* сетевые сбои poll'а не рвут флоу */
        }
      }, 3000)
    } catch (e) {
      const status = (e as { status?: number }).status
      if (status === 403) setError('Регистрация на этом сервере закрыта — обратитесь к администратору')
      else if (status === 429) setError('Слишком много попыток — подождите немного')
      else setError('Не удалось начать проверку — попробуйте позже')
    }
  }

  const simulateMutation = async () => {
    if (!info) return
    try {
      await api.post('/auth/phone/simulate', { verification_id: info.verification_id })
    } catch {
      setError('Не удалось имитировать звонок')
    }
  }

  return (
    <div className="flex h-full items-center justify-center">
      <div className="w-[380px] rounded-xl border border-border bg-panel p-8">
        <div className="mb-6 flex flex-col items-center gap-2">
          <MessageSquare className="size-10 text-accent" />
          <h1 className="text-lg font-semibold">Вход по номеру</h1>
        </div>

        {step === 'form' ? (
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void startMutation()
            }}
            className="flex flex-col gap-3"
          >
            {error && (
              <div className="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">{error}</div>
            )}
            <input
              value={formatRuPhone(phone)}
              onChange={(e) => setPhone(normalizeRuPhoneDigits(e.target.value))}
              placeholder="+7 (999) 123-45-67"
              inputMode="tel"
              className={inputCls}
            />
            <button
              type="submit"
              className="rounded-lg bg-accent py-2 text-sm font-medium text-white hover:bg-accent-hover"
            >
              Продолжить
            </button>
            <Link to="/login" className="rounded-lg border border-border py-2 text-center text-sm text-muted hover:border-accent hover:text-text">
              ← Войти по логину
            </Link>
          </form>
        ) : null}

        {step === 'call' && info ? (
          <div className="flex flex-col items-center gap-4 text-center">
            <PhoneCall className="size-8 text-accent" />
            <div className="text-sm text-muted">Позвоните со своего телефона на номер</div>
            <a href={`tel:${info.call_number.replace(/\D/g, '')}`} className="text-2xl font-bold text-accent">
              {info.call_number}
            </a>
            <div className="text-xs text-muted">
              {info.will_register
                ? 'После звонка аккаунт будет создан автоматически'
                : 'Сбросьте звонок после гудка — вход выполнится автоматически'}
            </div>
            <LoaderCircle className="size-4 animate-spin" />
            {info.mock ? (
              <button
                onClick={() => void simulateMutation()}
                className="rounded-lg border border-border py-2 text-sm text-muted hover:border-accent hover:text-text"
              >
                Симулировать звонок (MOCK)
              </button>
            ) : null}
            {error && (
              <div className="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">{error}</div>
            )}
            <Link to="/login" className="text-xs text-muted hover:text-accent">
              ← Назад
            </Link>
          </div>
        ) : null}

        {step === 'completing' ? (
          <div className="flex flex-col items-center gap-3 text-muted">
            <LoaderCircle className="size-5 animate-spin" />
            Завершаем вход…
          </div>
        ) : null}
      </div>
    </div>
  )
}
