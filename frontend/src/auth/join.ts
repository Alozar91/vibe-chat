/** Кодовое слово сервера (§19.5): X-Vibe-Join для неаутентифицированных
 * эндпоинтов. Веб вводит его на LoginPage при 403 join_code_required;
 * код хранится в localStorage (не секрет для владельца машины — как в мп).
 */

const KEY = 'vibe.joinCode'

export function getJoinCode(): string {
  try {
    return localStorage.getItem(KEY) ?? ''
  } catch {
    return ''
  }
}

export function setJoinCode(code: string): void {
  try {
    if (code) localStorage.setItem(KEY, code)
    else localStorage.removeItem(KEY)
  } catch {
    /* ignore */
  }
}
