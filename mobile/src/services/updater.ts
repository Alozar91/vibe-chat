/**
 * Обновление приложения изнутри (§8.2 mobile-release.md).
 *
 * Профиль → «Обновление» → «Проверить обновления»: GET /app/version
 * (тот же гейт, что баннер при старте), если latest > собственной —
 * скачивание APK со стенда (app_download_url из /server/info) через
 * expo-file-system в кэш приложения, затем content:// через FileProvider
 * expo-file-system → системный установщик (ACTION_VIEW, mime apk,
 * FLAG_GRANT_READ_URI_PERMISSION).
 *
 * Разрешения: в манифесте REQUEST_INSTALL_PACKAGES; если пользователь ещё
 * не выдал «установка из неизвестных источников» для приложения, установщик
 * сам предложит перейти в настройки (и наш UI даёт кнопку туда же).
 * versionCode монотонный — даунгрейд система не поставит (и это ок).
 */

import * as IntentLauncher from "expo-intent-launcher";
import * as FileSystem from "expo-file-system";
import Constants from "expo-constants";
import { fetchVersionGate } from "./app-version";
import { config } from "./config";

/** Результат проверки: latest !== null только если есть обновление. */
export interface UpdateCheckResult {
  /** Версия новее собственной (для текста «Доступна версия X»), иначе null. */
  latest: string | null;
  /** Сервер отдал адрес скачивания (иначе предложить обновление нельзя). */
  canDownload: boolean;
}

export async function checkForUpdate(): Promise<UpdateCheckResult> {
  const gate = await fetchVersionGate();
  return { latest: gate.latest, canDownload: Boolean(config.appDownloadUrl) };
}

const APK_FILE = "vibe-chat-update.apk";

/** Скачивание APK в кэш с прогрессом (0..1). Бросает при не-200. */
export async function downloadUpdate(
  onProgress: (fraction: number) => void,
): Promise<void> {
  const url = config.appDownloadUrl as string;
  const fileUri = `${FileSystem.cacheDirectory}${APK_FILE}`;
  await FileSystem.deleteAsync(fileUri, { idempotent: true });
  const resumable = FileSystem.createDownloadResumable(
    url,
    fileUri,
    {},
    (progress) => {
      const expected = progress.totalBytesExpectedToWrite;
      if (expected > 0) onProgress(Math.min(1, progress.totalBytesWritten / expected));
    },
  );
  const result = await resumable.downloadAsync();
  if (!result || result.status !== 200) {
    throw new Error(`HTTP ${result?.status ?? "?"}`);
  }
}

/** Открыть системный установщик для скачанного APK (content:// URI). */
export async function installDownloadedApk(): Promise<void> {
  const fileUri = `${FileSystem.cacheDirectory}${APK_FILE}`;
  const contentUri = await FileSystem.getContentUriAsync(fileUri);
  // ActivityAction — только Settings-экшены; VIEW задаётся сырой строкой
  await IntentLauncher.startActivityAsync("android.intent.action.VIEW", {
    data: contentUri,
    type: "application/vnd.android.package-archive",
    // FLAG_GRANT_READ_URI_PERMISSION — установщик должен прочитать наш файл
    flags: 1,
  });
}

/** Экран «Установка из неизвестных источников» для нашего пакета. */
export async function openUnknownSourcesSettings(): Promise<void> {
  // в enum v12 этого экшена нет — сырой строкой (как в Android Settings)
  await IntentLauncher.startActivityAsync(
    "android.settings.MANAGE_UNKNOWN_APP_SOURCES",
    { data: `package:${Constants.packageName}` },
  );
}
