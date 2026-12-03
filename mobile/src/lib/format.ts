/** Утилиты отображения. */

/** Прогрессивная маска российского номера: «+7 (999) 123-45-67» (§21.3).
 * Принимает что угодно (в т.ч. 8-…, 10 цифр); хвост короче полного формата —
 * промежуточное состояние при вводе. Пусто → "". */
export function formatRuPhone(raw: string): string {
  let d = (raw || "").replace(/\D/g, "");
  if (d.startsWith("8")) d = "7" + d.slice(1);
  if (d.length === 10) d = "7" + d;
  d = d.slice(0, 11);
  if (!d) return "";
  let out = "+7";
  if (d.length > 1) out += ` (${d.slice(1, 4)}`;
  if (d.length >= 4) out += ")";
  if (d.length > 4) out += ` ${d.slice(4, 7)}`;
  if (d.length > 7) out += `-${d.slice(7, 9)}`;
  if (d.length > 9) out += `-${d.slice(9, 11)}`;
  return out;
}

/** Цифры для отправки на бэкенд (канон 7XXXXXXXXXX): 8→7, 10 → 7-префикс. */
export function normalizeRuPhoneDigits(raw: string): string {
  let d = (raw || "").replace(/\D/g, "");
  if (d.startsWith("8")) d = "7" + d.slice(1);
  if (d.length === 10) d = "7" + d;
  return d.slice(0, 11);
}
