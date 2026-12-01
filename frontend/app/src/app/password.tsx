import { useEffect, useRef, useState } from 'react';
import { Alert, AppState, StyleSheet, Text, View } from 'react-native';

import { passwordChangeError } from '@/api/account';
import { errorMessage } from '@/api/client';
import { useAuth } from '@/auth/auth-context';
import { Screen } from '@/components/screen';
import { Button, Header, Message, PasswordField } from '@/components/ui';
import { AccountActions } from '@/features/account/actions';
import { colors, space } from '@/theme/tokens';

export default function PasswordScreen() {
  const { session } = useAuth();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const flight = useRef(false);
  const alive = useRef(true);
  function erase() { setCurrent(''); setNext(''); setConfirmation(''); }
  useEffect(() => {
    alive.current = true;
    const listener = AppState.addEventListener('change', state => { if (state !== 'active') erase(); });
    return () => { alive.current = false; listener.remove(); };
  }, []);
  async function submit() {
    if (flight.current) return;
    const invalid = passwordChangeError(current, next, confirmation); setError(invalid);
    if (invalid) return;
    flight.current = true; setPending(true);
    try {
      await new AccountActions(session).changePassword(current, next);
      Alert.alert('비밀번호 변경 완료', '기존 로그인 정보가 폐기되었습니다. 새 비밀번호로 다시 로그인해 주세요.');
    } catch (failure) {
      if (session.getSnapshot().status === 'anonymous') Alert.alert('비밀번호 변경 안내', errorMessage(failure));
      else if (alive.current) setError(errorMessage(failure));
    } finally { flight.current = false; if (alive.current) { setPending(false); erase(); } }
  }
  return <Screen>
    <Header title="비밀번호 변경" />
    <Text style={styles.description}>현재 비밀번호를 확인한 뒤 새 비밀번호로 변경합니다. 변경하면 모든 기존 토큰이 폐기되어 다시 로그인해야 합니다.</Text>
    <View style={styles.fields}>
      <PasswordField label="현재 비밀번호" value={current} onChangeText={value => { setCurrent(value); setError(null); }} maxLength={72} editable={!pending} autoComplete="off" textContentType="none" />
      <PasswordField label="새 비밀번호" value={next} onChangeText={value => { setNext(value); setError(null); }} maxLength={72} editable={!pending} hint="일반 회원: 8~20자, 영문·숫자·특수문자 중 2종 이상. 계정별 비밀번호 규칙이 적용됩니다." autoComplete="off" textContentType="none" />
      <PasswordField label="새 비밀번호 확인" value={confirmation} onChangeText={value => { setConfirmation(value); setError(null); }} maxLength={72} editable={!pending} autoComplete="off" textContentType="none" />
    </View>
    <Message>{error}</Message>
    <View style={styles.submit}><Button title="변경하기" loading={pending} onPress={() => { void submit(); }} /></View>
  </Screen>;
}
const styles = StyleSheet.create({
  description: { color: colors.secondary, fontSize: 13, lineHeight: 21, marginTop: space.lg },
  fields: { marginTop: space.xl }, submit: { marginTop: space.lg },
});
