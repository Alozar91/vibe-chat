/** Способы входа (§20.9): username и пароль. Телефон — отдельная секция
 * (PhoneAuthSection). Подтверждение текущим паролем требуется, если он задан;
 * у аккаунта, созданного по номеру (§20.8), пароля нет — задаётся без
 * подтверждения, после чего номер можно и отвязать (guard 409 снимается).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { usersApi } from '@/api/client'
import type { Me } from '@/api/types'

const inputCls =
  'w-full rounded-lg border border-border bg-panel-2 px-3 py-2 text-sm outline-none focus:border-accent'

function errText(e: unknown): string {
  const err = e as { status?: number; message?: string; detail?: string }
  switch (err?.status) {
    case 403:
      return err.detail === 'current password required' || !err.detail
        ? 'Неверный пароль'
        : 'Неверный пароль'
    case 409:
      return err.detail?.includes('password') || err.detail?.includes('phone')
        ? 'Сначала задайте пароль — иначе не останется способа входа'
        : 'Логин уже занят'
    case 422:
      return 'Логин: 3–32 символа (a-z, 0-9, _ -); пароль от 8 символов'
    case 502:
      return 'Сервис недоступен, попробуйте позже'
    default:
      return err?.message ?? 'Ошибка'
  }
}

export function AuthMethodsSection() {
  const me = useQuery({ queryKey: ['me'], queryFn: usersApi.me })
  const methods = useQuery({ queryKey: ['auth-methods'], queryFn: usersApi.authMethods })
  const queryClient = useQueryClient()

  const refresh = (m: Me) => {
    queryClient.setQueryData(['me'], m)
    void queryClient.invalidateQueries({ queryKey: ['auth-methods'] })
  }

  const [username, setUsername] = useState('')
  const [usernamePassword, setUsernamePassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [currentPassword, setCurrentPassword] = useState('')

  const changeUsername = useMutation({
    mutationFn: () => usersApi.changeUsername(username.trim().toLowerCase(), usernamePassword || undefined),
    onSuccess: refresh,
  })
  const changePassword = useMutation({
    mutationFn: () => usersApi.changePassword(newPassword, currentPassword || undefined),
    onSuccess: () => {
      setNewPassword('')
      setCurrentPassword('')
      void queryClient.invalidateQueries({ queryKey: ['auth-methods'] })
    },
  })

  const hasPassword = methods.data?.has_password ?? false
  const m = me.data

  return (
    <section className="mb-8 max-w-md">
      <h2 className="mb-3 text-sm font-semibold text-muted">Способы входа</h2>
      <div className="flex flex-col gap-4 rounded-xl border border-border bg-panel p-4">
        {/* Логин */}
        <div className="flex flex-col gap-2">
          <div className="text-sm">
            <span className="text-muted">Логин:</span> <span className="font-medium">{m?.username}</span>
          </div>
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="новый логин"
            className={inputCls}
          />
          {hasPassword && (
            <input
              type="password"
              value={usernamePassword}
              onChange={(e) => setUsernamePassword(e.target.value)}
              placeholder="текущий пароль"
              className={inputCls}
            />
          )}
          <div className="flex items-center gap-3">
            <button
              onClick={() => void changeUsername.mutate()}
              disabled={changeUsername.isPending || !username.trim()}
              className="rounded-lg border border-border px-3 py-1.5 text-sm text-muted hover:border-accent hover:text-text disabled:opacity-50"
            >
              Сменить логин
            </button>
            {changeUsername.isSuccess && <span className="text-xs text-emerald-400">Логин обновлён</span>}
            {(changeUsername.error || changeUsername.isError) && (
              <span className="text-xs text-red-400">{errText(changeUsername.error)}</span>
            )}
          </div>
        </div>

        {/* Пароль */}
        <div className="flex flex-col gap-2">
          <div className="text-sm">
            <span className="text-muted">Пароль:</span>{' '}
            {hasPassword ? <span>задан</span> : <span className="text-amber-400">не задан (вход только по номеру)</span>}
          </div>
          {hasPassword && (
            <input
              type="password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              placeholder="текущий пароль"
              className={inputCls}
            />
          )}
          <input
            type="password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder={hasPassword ? 'новый пароль' : 'задать пароль (от 8 символов)'}
            className={inputCls}
          />
          <div className="flex items-center gap-3">
            <button
              onClick={() => void changePassword.mutate()}
              disabled={changePassword.isPending || newPassword.length < 8}
              className="rounded-lg border border-border px-3 py-1.5 text-sm text-muted hover:border-accent hover:text-text disabled:opacity-50"
            >
              {hasPassword ? 'Сменить пароль' : 'Задать пароль'}
            </button>
            {changePassword.isSuccess && <span className="text-xs text-emerald-400">Пароль сохранён</span>}
            {changePassword.error && <span className="text-xs text-red-400">{errText(changePassword.error)}</span>}
          </div>
        </div>
      </div>
    </section>
  )
}
