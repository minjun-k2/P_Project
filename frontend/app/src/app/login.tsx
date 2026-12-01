import { useRef, useState } from 'react';
import type { ComponentRef } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import type { TextInput } from 'react-native';
import { router, useLocalSearchParams } from 'expo-router';

import { ApiError, errorMessage } from '@/api/client';
import { useAuth } from '@/auth/auth-context';
import { Screen } from '@/components/screen';
import { Button, Checkbox, Field, Header, Message, PasswordField, TextLink } from '@/components/ui';
import { colors, fontSize, space } from '@/theme/tokens';

export default function LoginScreen() {
  const { session } = useAuth();
  const { registered } = useLocalSearchParams<{ registered?: string }>();
  const [loginId, setLoginId] = useState('');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [invalidPassword, setInvalidPassword] = useState(false);
  const submitting = useRef(false);
  const passwordInput = useRef<ComponentRef<typeof TextInput>>(null);

  function clearError() { setError(''); setInvalidPassword(false); }

  async function submit() {
    if (submitting.current) return;
    clearError();
    // Existing administrator IDs can exceed the public signup rule; match Login DTO limits here.
    if (!loginId.trim() || loginId.length > 50 || !password || password.length > 72) {
      setError('아이디와 비밀번호를 입력해 주세요.');
      return;
    }
    submitting.current = true;
    setPending(true);
    try {
      await session.login({ login_id: loginId.trim(), password }, remember);
      setPassword('');
      router.replace('/consultation');
    } catch (failure) {
      setError(errorMessage(failure));
      setInvalidPassword(failure instanceof ApiError && [605, 606].includes(failure.code ?? 0));
    } finally {
      submitting.current = false;
      setPending(false);
    }
  }

  return <Screen>
    <Header />
    <Text accessibilityRole="header" style={styles.title}>다시 만나서 반가워요</Text>
    <Text style={styles.subtitle}>아이디와 비밀번호로 로그인하세요.</Text>
    {registered === '1' ? <View style={styles.success}><Message success>가입이 완료되었습니다. 로그인해 주세요.</Message></View> : null}
    <Field label="아이디" value={loginId} onChangeText={value => { setLoginId(value); clearError(); }}
      placeholder="아이디" autoComplete="username" textContentType="username" maxLength={50} editable={!pending}
      returnKeyType="next" onSubmitEditing={() => passwordInput.current?.focus()} />
    <PasswordField label="비밀번호" value={password} inputRef={passwordInput} onChangeText={value => { setPassword(value); clearError(); }}
      placeholder="비밀번호" autoComplete="current-password" textContentType="password" maxLength={72} editable={!pending}
      error={invalidPassword ? error : undefined} returnKeyType="go" onSubmitEditing={() => { void submit(); }} />
    {!invalidPassword && error ? <Message>{error}</Message> : null}
    <Checkbox label="로그인 상태 유지" checked={remember} onChange={() => setRemember(value => !value)} disabled={pending} />
    <View style={styles.actions}><Button title="로그인" loading={pending} onPress={() => { void submit(); }} /></View>
    <View style={styles.signup}><Text style={styles.signupText}>처음이신가요?</Text><TextLink label="회원가입" disabled={pending} onPress={() => router.replace('/signup')} /></View>
  </Screen>;
}

const styles = StyleSheet.create({
  title: { color: colors.text, fontSize: fontSize.heading, fontWeight: '800', marginBottom: space.sm, lineHeight: 28 },
  subtitle: { color: colors.secondary, fontSize: fontSize.body, lineHeight: 22, marginBottom: space.xxl },
  success: { marginTop: -space.lg, marginBottom: space.lg },
  actions: { marginTop: space.xl },
  signup: { marginTop: space.sm, flexDirection: 'row', justifyContent: 'center', alignItems: 'center' },
  signupText: { color: colors.secondary, fontSize: fontSize.body },
});
