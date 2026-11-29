import { useRef, useState } from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { router } from 'expo-router';

import { ApiError, errorMessage } from '@/api/client';
import { useAuth } from '@/auth/auth-context';
import { emptyAgreements, validLoginId, validateSignup } from '@/auth/validation';
import type { SignupFields } from '@/auth/validation';
import { Screen } from '@/components/screen';
import { Button, Checkbox, Field, Header, Message, PasswordField } from '@/components/ui';
import { agreementItems, agreementNotice, historySummary } from '@/content/agreements';
import { colors, fontSize, radius, space } from '@/theme/tokens';

export default function SignupScreen() {
  const { session } = useAuth();
  const [loginId, setLoginId] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [nickname, setNickname] = useState('');
  const [agreements, setAgreements] = useState(emptyAgreements);
  const [saveHistory, setSaveHistory] = useState(false);
  const [checkedId, setCheckedId] = useState<string | null>(null);
  const [available, setAvailable] = useState(false);
  const [checking, setChecking] = useState(false);
  const [pending, setPending] = useState(false);
  const [errors, setErrors] = useState<Partial<Record<keyof SignupFields, string>>>({});
  const [serverError, setServerError] = useState('');
  const [detail, setDetail] = useState<{ title: string; summary: string } | null>(null);
  const submitting = useRef(false);
  const checkFlight = useRef(false);
  const currentId = useRef(loginId);
  const allRequired = Object.values(agreements).every(Boolean);

  function clearField(field: keyof SignupFields) {
    setErrors(previous => ({ ...previous, [field]: undefined }));
    setServerError('');
  }

  async function checkId() {
    if (checkFlight.current || submitting.current) return;
    if (!validLoginId(loginId)) {
      setErrors(previous => ({ ...previous, loginId: '아이디는 영문·숫자 4~20자로 입력해 주세요.' }));
      return;
    }
    const requested = loginId;
    checkFlight.current = true;
    setChecking(true);
    clearField('loginId');
    try {
      const response = await session.api.availability(requested);
      // Ignore a response for an ID edited while the request was running.
      if (currentId.current !== requested) return;
      setCheckedId(requested);
      setAvailable(response.available === true);
      if (!response.available) setErrors(previous => ({ ...previous, loginId: '이미 사용 중인 아이디입니다.' }));
    } catch (failure) {
      if (currentId.current === requested) setErrors(previous => ({ ...previous, loginId: errorMessage(failure) }));
    } finally {
      checkFlight.current = false;
      setChecking(false);
    }
  }

  async function submit() {
    if (submitting.current || checkFlight.current) return;
    const validation = validateSignup({ loginId, password, confirmation, nickname, agreements });
    if (!validation.loginId && (checkedId !== loginId || !available)) validation.loginId = '아이디 중복 확인을 해 주세요.';
    setErrors(validation);
    setServerError('');
    if (Object.keys(validation).length) return;
    submitting.current = true;
    setPending(true);
    try {
      await session.api.signup({ login_id: loginId, password, ...(nickname ? { nickname } : {}), agreements, save_history: saveHistory });
      setPassword('');
      setConfirmation('');
      router.replace({ pathname: '/login', params: { registered: '1' } });
    } catch (failure) {
      const message = errorMessage(failure);
      if (failure instanceof ApiError && failure.code === 602) {
        setCheckedId(null);
        setAvailable(false);
        setErrors({ loginId: message });
      } else if (failure instanceof ApiError && failure.code === 603) setErrors({ password: message });
      else if (failure instanceof ApiError && failure.code === 604) setErrors({ agreements: message });
      else setServerError(message);
    } finally {
      submitting.current = false;
      setPending(false);
    }
  }

  return <Screen>
    <Header title="회원가입" />
    <Field label="아이디" value={loginId} onChangeText={value => {
      currentId.current = value; setLoginId(value); setCheckedId(null); setAvailable(false); clearField('loginId');
    }} placeholder="영문·숫자 4~20자" autoComplete="username-new" textContentType="username" maxLength={20}
      editable={!pending} error={errors.loginId} right={
        <Pressable accessibilityRole="button" accessibilityLabel="아이디 중복 확인" disabled={pending || checking}
          onPress={() => { void checkId(); }} style={styles.checkId}>
          <Text style={[styles.checkIdText, checkedId === loginId && available && styles.available]}>{checking ? '확인 중' : checkedId === loginId && available ? '사용 가능' : '중복 확인'}</Text>
        </Pressable>
      } />
    <PasswordField label="비밀번호" value={password} onChangeText={value => { setPassword(value); clearField('password'); }}
      placeholder="8~20자, 영문·숫자·기호 2종 이상" maxLength={20} editable={!pending} error={errors.password}
      autoComplete="new-password" textContentType="newPassword" />
    <PasswordField label="비밀번호 확인" value={confirmation} onChangeText={value => { setConfirmation(value); clearField('confirmation'); }}
      placeholder="비밀번호를 한 번 더 입력하세요" maxLength={20} editable={!pending} error={errors.confirmation}
      autoComplete="new-password" textContentType="newPassword" />
    <Field label="닉네임" value={nickname} onChangeText={value => { setNickname(value); clearField('nickname'); }}
      placeholder="앱에서 부를 이름 (선택, 2~12자)" editable={!pending} error={errors.nickname}
      autoComplete="off" textContentType="nickname" />
    <View style={styles.agreementBox}>
      <Checkbox label="필수 항목 모두 동의" checked={allRequired} disabled={pending} strong onChange={() => {
        const next = !allRequired;
        setAgreements({ terms: next, sensitive_info: next, external_ai: next, not_diagnosis: next });
        clearField('agreements');
      }} />
      <View style={styles.divider} />
      {agreementItems.map(item => <Checkbox key={item.key} label={item.label} badge="필수" checked={agreements[item.key]} disabled={pending}
        onChange={() => { setAgreements(previous => ({ ...previous, [item.key]: !previous[item.key] })); clearField('agreements'); }}
        onDetail={() => setDetail({ title: item.label, summary: item.summary })} />)}
      <Checkbox label="상담 기록 저장" badge="선택" checked={saveHistory} disabled={pending} onChange={() => setSaveHistory(value => !value)}
        onDetail={() => setDetail({ title: '상담 기록 저장', summary: historySummary })} />
    </View>
    <Message>{errors.agreements}</Message>
    <Text style={styles.notice}>{agreementNotice}</Text>
    <Text style={styles.notice}>비밀번호는 찾을 수 없으니 잘 기억해 주세요. 닉네임을 생략하면 아이디를 사용합니다.</Text>
    <Message>{serverError}</Message>
    <View style={styles.actions}><Button title="가입하기" loading={pending} disabled={checking} onPress={() => { void submit(); }} /></View>
    <Modal visible={detail !== null} animationType="slide" presentationStyle="pageSheet" onRequestClose={() => setDetail(null)}>
      <SafeAreaView style={styles.modal}>
        <View style={styles.modalContent}><Header title="동의 내용 안내" onBack={() => setDetail(null)} />
          <ScrollView contentContainerStyle={styles.modalScroll}><Text accessibilityRole="header" style={styles.detailTitle}>{detail?.title}</Text>
            <Text style={styles.detailNotice}>{agreementNotice}</Text><Text style={styles.summary}>{detail?.summary}</Text></ScrollView>
          <Button title="확인" onPress={() => setDetail(null)} />
        </View>
      </SafeAreaView>
    </Modal>
  </Screen>;
}

const styles = StyleSheet.create({
  checkId: { minWidth: 80, minHeight: 44, paddingHorizontal: space.md, justifyContent: 'center', alignItems: 'center' },
  checkIdText: { fontSize: fontSize.label, fontWeight: '600', color: colors.primary },
  available: { color: colors.success },
  agreementBox: { borderWidth: 1, borderColor: colors.border, borderRadius: radius.card, paddingHorizontal: 14, paddingVertical: space.sm },
  divider: { height: 1, backgroundColor: colors.border, marginVertical: space.xs },
  notice: { fontSize: fontSize.caption, lineHeight: 18, color: colors.secondary, marginTop: space.sm },
  actions: { marginTop: space.lg, marginBottom: space.lg },
  modal: { flex: 1, backgroundColor: colors.background },
  modalContent: { flex: 1, width: '100%', maxWidth: 480, alignSelf: 'center', paddingHorizontal: space.xl, paddingBottom: space.lg },
  modalScroll: { paddingVertical: space.xl },
  detailTitle: { fontSize: fontSize.heading, fontWeight: '700', color: colors.text, marginBottom: space.lg },
  detailNotice: { color: colors.warning, fontSize: fontSize.label, lineHeight: 20, marginBottom: space.lg },
  summary: { color: colors.text, fontSize: fontSize.body, lineHeight: 25 },
});
