/**
 * Секция «Обновление» в профиле (§8.2 mobile-release.md): проверка версии
 * (GET /app/version) и скачивание+установка APK со стенда (app_download_url).
 * Сервис — src/services/updater.ts.
 */

import { Pressable, StyleSheet, Text, View } from "react-native";
import { useState } from "react";
import Constants from "expo-constants";
import {
  checkForUpdate,
  downloadUpdate,
  installDownloadedApk,
  openUnknownSourcesSettings,
} from "../services/updater";
import { ownVersion } from "../services/app-version";
import { t } from "../i18n/ru";
import { theme, useThemedStyles } from "../theme";

type Phase =
  | "idle" // кнопка «Проверить обновления»
  | "checking"
  | "uptodate"
  | "available" // есть обновление, ждём «Скачать и установить»
  | "downloading"
  | "installing"
  | "noUrl"; // обновление есть, но адрес скачивания сервер не отдал

export function UpdateSection() {
  const styles = useStyles();
  const versionCode = Constants.expoConfig?.android?.versionCode;
  const [phase, setPhase] = useState<Phase>("idle");
  const [latest, setLatest] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [installerOpened, setInstallerOpened] = useState(false);

  const check = async () => {
    setError(null);
    setInstallerOpened(false);
    setPhase("checking");
    try {
      const res = await checkForUpdate();
      setLatest(res.latest);
      if (!res.latest) setPhase("uptodate");
      else if (!res.canDownload) setPhase("noUrl");
      else setPhase("available");
    } catch {
      setPhase("idle");
      setError(t("upd.error", { error: t("upd.errNetwork") }));
    }
  };

  const downloadAndInstall = async () => {
    setError(null);
    setInstallerOpened(false);
    setPhase("downloading");
    setProgress(0);
    try {
      await downloadUpdate(setProgress);
    } catch (e) {
      setPhase("available");
      setError(t("upd.error", { error: e instanceof Error ? e.message : "?" }));
      return;
    }
    setPhase("installing");
    try {
      await installDownloadedApk();
      setInstallerOpened(true);
      setPhase("available");
    } catch {
      // чаще всего: не выдано «установка из неизвестных источников»
      setPhase("available");
      setInstallerOpened(false);
      setError(t("upd.needPerm"));
    }
  };

  const versionLabel = versionCode ? `${ownVersion} (${versionCode})` : ownVersion;

  return (
    <View>
      <View style={styles.row}>
        <Text style={styles.version}>{t("upd.version", { ver: versionLabel })}</Text>
        <Pressable
          style={[styles.btn, phase === "idle" ? null : styles.btnDisabled]}
          onPress={() => void check()}
          disabled={phase !== "idle" && phase !== "uptodate" && phase !== "available"}
        >
          <Text style={styles.btnText}>
            {phase === "checking" ? t("upd.checking") : t("upd.check")}
          </Text>
        </Pressable>
      </View>

      {phase === "uptodate" ? <Text style={styles.status}>{t("upd.uptodate", { ver: ownVersion })}</Text> : null}
      {phase === "noUrl" ? <Text style={styles.status}>{t("upd.noUrl")}</Text> : null}

      {phase === "available" || phase === "downloading" || phase === "installing" ? (
        <>
          {latest ? <Text style={styles.status}>{t("upd.available", { ver: latest })}</Text> : null}
          {phase === "downloading" ? (
            <Text style={styles.status}>
              {t("upd.downloading", { pct: Math.round(progress * 100) })}
            </Text>
          ) : (
            <Pressable style={styles.btn} onPress={() => void downloadAndInstall()}>
              <Text style={styles.btnText}>{t("upd.download")}</Text>
            </Pressable>
          )}
          {installerOpened ? <Text style={styles.status}>{t("upd.installerOpened")}</Text> : null}
        </>
      ) : null}

      {error ? (
        <>
          <Text style={styles.error}>{error}</Text>
          {error === t("upd.needPerm") ? (
            <Pressable style={styles.linkBtn} onPress={() => void openUnknownSourcesSettings()}>
              <Text style={styles.linkText}>{t("upd.settings")}</Text>
            </Pressable>
          ) : null}
        </>
      ) : null}
    </View>
  );
}

const useStyles = () =>
  useThemedStyles(() =>
    StyleSheet.create({
      row: { flexDirection: "row", alignItems: "center", gap: theme.spacing.md },
      version: { fontSize: theme.font.md, color: theme.colors.text },
      status: {
        fontSize: theme.font.sm,
        color: theme.colors.textSecondary,
        marginTop: theme.spacing.xs,
      },
      btn: {
        backgroundColor: theme.colors.primary,
        borderRadius: theme.radius.sm,
        paddingHorizontal: theme.spacing.md,
        paddingVertical: 6,
      },
      btnDisabled: { opacity: 0.5 },
      btnText: { color: theme.colors.primaryText, fontSize: theme.font.sm, fontWeight: "600" },
      linkBtn: { marginTop: theme.spacing.xs, paddingVertical: 4 },
      linkText: { color: theme.colors.primary, fontSize: theme.font.sm, fontWeight: "600" },
      error: {
        fontSize: theme.font.sm,
        color: theme.colors.danger,
        marginTop: theme.spacing.xs,
      },
    })
  );
