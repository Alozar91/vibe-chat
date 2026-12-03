/**
 * Секция «Способы входа» в профиле (§20.9, паритет с вебом): смена username
 * и задание/смена пароля. Пароль задан → подтверждение текущим (бэкенд
 * проверяет ROPC через брокера §21); аккаунт из телефона без пароля →
 * задаётся без подтверждения, после чего номер можно отвязать.
 */

import { useEffect, useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, View } from "react-native";
import { usersApi } from "../api/endpoints";
import type { ApiError } from "../services/api-client";
import { useSession } from "../stores/session";
import { t } from "../i18n/ru";
import { theme, useThemedStyles } from "../theme";

const USERNAME_RE = /^[a-z0-9_-]{3,32}$/;

export function AuthMethodsSection() {
  const styles = useStyles();
  const sessionUser = useSession((s) => s.user);
  const [loading, setLoading] = useState(true);
  const [hasPassword, setHasPassword] = useState<boolean | null>(null);
  // редактор логина
  const [editLogin, setEditLogin] = useState(false);
  const [newLogin, setNewLogin] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  // редактор пароля
  const [editPassword, setEditPassword] = useState(false);
  const [newPassword, setNewPassword] = useState("");
  const [repeatPassword, setRepeatPassword] = useState("");
  const [currentPassword, setCurrentPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const load = () => {
    usersApi
      .authMethods()
      .then((m) => setHasPassword(m.has_password))
      .catch(() => setHasPassword(null))
      .finally(() => setLoading(false));
  };
  useEffect(() => load(), []);

  const reset = () => {
    setEditLogin(false);
    setEditPassword(false);
    setNewLogin("");
    setLoginPassword("");
    setNewPassword("");
    setRepeatPassword("");
    setCurrentPassword("");
    setError(null);
  };

  const errText = (e: unknown): string => {
    const status = (e as ApiError).status;
    const msg = String((e as Error).message ?? "");
    if (msg.includes("409") || status === 409) return t("am.loginTaken");
    if (msg.includes("403") || status === 403) return t("am.wrongPassword");
    if (msg.includes("422") || status === 422) return t("am.invalidLogin");
    return t("am.error", { error: msg });
  };

  const saveLogin = async () => {
    if (!USERNAME_RE.test(newLogin)) {
      setError(t("am.invalidLogin"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const u = await usersApi.changeUsername(newLogin, hasPassword ? loginPassword : undefined);
      useSession.getState().setUser(sessionUser ? { ...sessionUser, username: u.username } : sessionUser);
      load();
      setSaved(t("am.loginChanged", { login: u.username }));
      reset();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const savePassword = async () => {
    if (newPassword.length < 8) {
      setError(t("am.passwordTooShort"));
      return;
    }
    if (newPassword !== repeatPassword) {
      setError(t("am.passwordMismatch"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await usersApi.changePassword(newPassword, hasPassword ? currentPassword : undefined);
      setHasPassword(true);
      setSaved(t("am.passwordChanged"));
      reset();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <ActivityIndicator style={styles.loader} color={theme.colors.primary} />;

  return (
    <View>
      {saved ? <Text style={styles.saved}>{saved}</Text> : null}

      {/* Логин */}
      <Text style={styles.label}>{t("am.login")}</Text>
      <Text style={styles.value}>@{sessionUser?.username ?? "—"}</Text>
      {!editLogin ? (
        <Pressable style={styles.link} onPress={() => setEditLogin(true)}>
          <Text style={styles.linkText}>{t("am.changeLogin")}</Text>
        </Pressable>
      ) : (
        <View style={styles.editBlock}>
          <TextInput
            style={styles.input}
            placeholder={t("am.newLogin")}
            placeholderTextColor={theme.colors.textSecondary}
            autoCapitalize="none"
            autoCorrect={false}
            value={newLogin}
            onChangeText={setNewLogin}
            editable={!busy}
          />
          {hasPassword ? (
            <TextInput
              style={styles.input}
              placeholder={t("am.currentPassword")}
              placeholderTextColor={theme.colors.textSecondary}
              secureTextEntry
              value={loginPassword}
              onChangeText={setLoginPassword}
              editable={!busy}
            />
          ) : null}
          {error && editLogin ? <Text style={styles.error}>{error}</Text> : null}
          <View style={styles.row}>
            <Pressable style={[styles.btn, busy && styles.disabled]} onPress={() => void saveLogin()} disabled={busy}>
              {busy ? <ActivityIndicator color="#fff" /> : <Text style={styles.btnText}>{t("common.save")}</Text>}
            </Pressable>
            <Pressable style={styles.cancel} onPress={reset} disabled={busy}>
              <Text style={styles.cancelText}>{t("common.cancel")}</Text>
            </Pressable>
          </View>
        </View>
      )}

      {/* Пароль */}
      <Text style={styles.label}>{t("am.password")}</Text>
      <Text style={styles.value}>{hasPassword ? t("am.passwordSet") : t("am.passwordNone")}</Text>
      {!editPassword ? (
        <Pressable style={styles.link} onPress={() => setEditPassword(true)}>
          <Text style={styles.linkText}>{hasPassword ? t("am.changePassword") : t("am.setPassword")}</Text>
        </Pressable>
      ) : (
        <View style={styles.editBlock}>
          <TextInput
            style={styles.input}
            placeholder={hasPassword ? t("am.currentPassword") : t("am.newPasswordHint")}
            placeholderTextColor={theme.colors.textSecondary}
            secureTextEntry
            value={hasPassword ? currentPassword : newPassword}
            onChangeText={hasPassword ? setCurrentPassword : setNewPassword}
            editable={!busy}
          />
          <TextInput
            style={styles.input}
            placeholder={t("am.newPasswordHint")}
            placeholderTextColor={theme.colors.textSecondary}
            secureTextEntry
            value={hasPassword ? newPassword : repeatPassword}
            onChangeText={hasPassword ? setNewPassword : setRepeatPassword}
            editable={!busy}
          />
          {hasPassword ? (
            <TextInput
              style={styles.input}
              placeholder={t("am.repeatPassword")}
              placeholderTextColor={theme.colors.textSecondary}
              secureTextEntry
              value={repeatPassword}
              onChangeText={setRepeatPassword}
              editable={!busy}
            />
          ) : null}
          {error && !editLogin ? <Text style={styles.error}>{error}</Text> : null}
          <View style={styles.row}>
            <Pressable style={[styles.btn, busy && styles.disabled]} onPress={() => void savePassword()} disabled={busy}>
              {busy ? <ActivityIndicator color="#fff" /> : <Text style={styles.btnText}>{t("common.save")}</Text>}
            </Pressable>
            <Pressable style={styles.cancel} onPress={reset} disabled={busy}>
              <Text style={styles.cancelText}>{t("common.cancel")}</Text>
            </Pressable>
          </View>
        </View>
      )}
    </View>
  );
}

const useStyles = () =>
  useThemedStyles(() =>
    StyleSheet.create({
      loader: { marginVertical: 8 },
      saved: { color: theme.colors.accentGreen, fontSize: theme.font.sm, marginBottom: 4 },
      label: { fontSize: theme.font.sm, color: theme.colors.textSecondary, marginTop: 10 },
      value: { fontSize: theme.font.md, color: theme.colors.text, marginTop: 2 },
      link: { paddingVertical: 6 },
      linkText: { color: theme.colors.primary, fontSize: theme.font.sm, fontWeight: "600" },
      editBlock: { gap: 8, marginTop: 6 },
      input: {
        borderWidth: 1,
        borderColor: theme.colors.border,
        borderRadius: theme.radius.sm,
        backgroundColor: theme.colors.surface,
        paddingHorizontal: theme.spacing.md,
        paddingVertical: 10,
        color: theme.colors.text,
        fontSize: theme.font.md,
      },
      row: { flexDirection: "row", alignItems: "center", gap: 12 },
      btn: {
        backgroundColor: theme.colors.primary,
        borderRadius: theme.radius.sm,
        paddingHorizontal: theme.spacing.lg,
        paddingVertical: 10,
      },
      disabled: { opacity: 0.5 },
      btnText: { color: theme.colors.primaryText, fontSize: theme.font.sm, fontWeight: "600" },
      cancel: { paddingVertical: 10, paddingHorizontal: 8 },
      cancelText: { color: theme.colors.textSecondary, fontSize: theme.font.sm },
      error: { color: theme.colors.danger, fontSize: theme.font.sm },
    })
  );
