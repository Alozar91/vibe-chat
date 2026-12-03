/**
 * Секция «Телефон» в профиле (§20.7 mobile): показать номер, отвязка.
 * Привязка нового номера на мобильном НЕ делается (web-only, §20.7) —
 * флоу звонка из мобильного браузера негативно влияет на UX, а от вёрстки
 * SPI-страниц в Custom Tab смысла нет. Отвязка — нативно (одна кнопка).
 */

import { useEffect, useState } from "react";
import { ActivityIndicator, Alert, Pressable, StyleSheet, Text, View } from "react-native";
import { usersApi } from "../api/endpoints";
import type { User } from "../api/types";
import { useSession } from "../stores/session";
import { formatRuPhone } from "../lib/format";
import { t } from "../i18n/ru";
import { theme, useThemedStyles } from "../theme";

export function PhoneSection() {
  const styles = useStyles();
  const sessionUser = useSession((s) => s.user);
  const [loading, setLoading] = useState(true);
  const [hasPassword, setHasPassword] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    usersApi
      .authMethods()
      .then((m) => setHasPassword(m.has_password))
      .catch(() => setHasPassword(null))
      .finally(() => setLoading(false));
  }, []);

  const phone = sessionUser?.phone ?? null;

  const onUnbind = () => {
    Alert.alert(t("profile.phoneUntieConfirm"), undefined, [
      { text: t("common.cancel"), style: "cancel" },
      {
        text: t("profile.phoneUntie"),
        style: "destructive",
        onPress: () => {
          setBusy(true);
          usersApi
            .unbindPhone()
            .then(() => {
              // MeOut больше не содержит номер — синхронизируем шапку/секции
              useSession.getState().setUser(
                sessionUser ? { ...sessionUser, phone: null } : sessionUser,
              );
              setHasPassword((v) => v); // пароль не менялся
            })
            .catch((e: unknown) => {
              const msg = e instanceof Error ? e.message : t("common.unknownError");
              if (String(e).includes("409")) {
                Alert.alert(t("profile.phoneUntie"), t("profile.phoneUntieNeedPassword"));
              } else {
                Alert.alert(t("profile.phoneUntie"), t("profile.phoneUntieError", { error: msg }));
              }
            })
            .finally(() => setBusy(false));
        },
      },
    ]);
  };

  if (loading) {
    return (
      <ActivityIndicator style={styles.loader} color={theme.colors.primary} />
    );
  }

  return (
    <View>
      <Text style={styles.label}>{t("profile.phone")}</Text>
      <View style={styles.phoneRow}>
        <Text style={styles.phoneText} numberOfLines={1} ellipsizeMode="middle">
          {phone ? formatRuPhone(phone) : t("profile.phoneNone")}
        </Text>
      </View>
      {phone ? (
        <Pressable style={styles.unbindBtn} onPress={onUnbind} disabled={busy}>
          {busy ? (
            <ActivityIndicator color={theme.colors.danger} />
          ) : (
            <Text style={styles.unbindText}>{t("profile.phoneUntie")}</Text>
          )}
        </Pressable>
      ) : null}
      {phone && hasPassword === false ? (
        <Text style={styles.hint}>{t("profile.phoneUntieNeedPassword")}</Text>
      ) : null}
    </View>
  );
}

const useStyles = () => useThemedStyles(() => StyleSheet.create({
  loader: { marginVertical: theme.spacing.md },
  label: { fontSize: theme.font.sm, color: theme.colors.textSecondary, marginBottom: 4 },
  phoneRow: {
    borderWidth: 1,
    borderColor: theme.colors.border,
    borderRadius: theme.radius.sm,
    backgroundColor: theme.colors.surface,
    paddingVertical: 12,
    paddingHorizontal: theme.spacing.md,
    marginBottom: theme.spacing.sm,
  },
  phoneText: { fontSize: theme.font.md, color: theme.colors.text },
  unbindBtn: {
    borderWidth: 1,
    borderColor: theme.colors.danger,
    borderRadius: theme.radius.sm,
    alignItems: "center",
    paddingVertical: 12,
    marginBottom: theme.spacing.sm,
  },
  unbindText: { color: theme.colors.danger, fontSize: theme.font.md, fontWeight: "500" },
  hint: { fontSize: theme.font.sm, color: theme.colors.textSecondary, marginBottom: theme.spacing.md },
}));
