/**
 * Auth-брокер (§21): вход/refresh/logout через БЭКЕНД — Keycloak невидим.
 * KC-token endpoint клиентом больше не вызывается (public-клиенты realm
 * отключены, §21.4); все токены приходят из /auth/* бэкенда.
 */
import { config } from "./config";

export interface TokenResponse {
  access_token: string;
  refresh_token?: string;
  expires_in: number;
  refresh_expires_in?: number;
  token_type: string;
}

export class AuthError extends Error {
  constructor(
    public error: string,
    public errorDescription: string,
    public status: number
  ) {
    super(`${error}: ${errorDescription}`);
  }
}

// ── Auth-брокер (§21): вход/refresh/logout через БЭКЕНД — KC невидим ───────
// Единственный путь парольного входа: POST /auth/login|refresh|logout.
// X-Vibe-Join добавляет api-client; здесь — свой fetch (нет ещё токена сессии).

const JOIN_HEADER = (): Record<string, string> =>
  config.joinCode ? { "X-Vibe-Join": config.joinCode } : {};

function brokerError(status: number, detail: string): AuthError {
  const known: Record<string, string> = {
    invalid_credentials: "Неверный логин или пароль",
    account_not_set_up: "Аккаунт не активирован — завершите настройку учётной записи",
    account_disabled: "Аккаунт отключён",
    join_code_required: "Неверное кодовое слово сервера",
  };
  if (status === 429) return new AuthError("rate_limited", "Слишком много попыток — подождите минуту", 429);
  if (status === 502) return new AuthError("kc_unavailable", "Сервис аутентификации недоступен, попробуйте позже", 502);
  if (status === 503) return new AuthError("broker_not_configured", "Вход не настроен на сервере", 503);
  return new AuthError(detail || "unknown_error", known[detail] ?? `Ошибка входа (${status})`, status);
}

async function brokerRequest(path: string, body: Record<string, string>): Promise<TokenResponse> {
  let response: Response;
  try {
    response = await fetch(`${config.apiBase}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json", ...JOIN_HEADER() },
      body: JSON.stringify(body),
    });
  } catch {
    throw new AuthError("network_error", "Сервер недоступен", 0);
  }
  const data = (await response.json().catch(() => ({}))) as {
    detail?: string;
    access_token?: string;
    refresh_token?: string;
    expires_in?: number;
    token_type?: string;
  };
  if (!response.ok || !data.access_token) {
    // /auth/logout отвечает 204 — валидный случай без тела
    if (response.ok) {
      return { access_token: "", refresh_token: "", expires_in: 0, token_type: "Bearer" };
    }
    throw brokerError(response.status, data.detail ?? "");
  }
  return {
    access_token: data.access_token,
    refresh_token: data.refresh_token,
    expires_in: data.expires_in ?? 300,
    token_type: data.token_type ?? "Bearer",
  };
}

/** Вход (§21): POST /auth/login — ROPC выполняет бэкенд, клиент не видит KC. */
export function brokerLogin(username: string, password: string): Promise<TokenResponse> {
  return brokerRequest("/auth/login", { username, password });
}

/** Обновление пары (§21): POST /auth/refresh через бэкенд. */
export function brokerRefresh(refresh_token: string): Promise<TokenResponse> {
  return brokerRequest("/auth/refresh", { refresh_token });
}

/** Revoke refresh-токена (§21): POST /auth/logout. Ошибка не фатальна. */
export async function brokerLogout(refresh_token: string): Promise<void> {
  try {
    await fetch(`${config.apiBase}/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...JOIN_HEADER() },
      body: JSON.stringify({ refresh_token }),
    });
  } catch {
    // best-effort: локальная очистка всё равно идёт
  }
}
