import { useCallback, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { ActivityIndicator, Alert, AppState, KeyboardAvoidingView, Modal, Platform, Pressable, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';
import { router, useFocusEffect } from 'expo-router';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';

import { nicknameError } from '@/api/account';
import { ApiError, errorMessage } from '@/api/client';
import { HistoryApi } from '@/api/history';
import { useAuth } from '@/auth/auth-context';
import { Screen } from '@/components/screen';
import { Button, Field, Header, Message, PasswordField } from '@/components/ui';
import { agreementItems, agreementNotice, historySummary } from '@/content/agreements';
import { AccountActions } from '@/features/account/actions';
import { historyDeleted } from '@/features/history/events';
import { colors, fontSize, radius, space } from '@/theme/tokens';

export default function SettingsScreen() {
  const { session, user } = useAuth();
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [nickname, setNickname] = useState('');
  const [legal, setLegal] = useState(false);
  const [withdrawal, setWithdrawal] = useState(false);
  const [password, setPassword] = useState('');
  const [withdrawError, setWithdrawError] = useState<string | null>(null);
  const flight = useRef(false);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    const listener = AppState.addEventListener('change', state => { if (state !== 'active') setPassword(''); });
    return () => { alive.current = false; listener.remove(); };
  }, []);
  useFocusEffect(useCallback(() => {
    const abort = new AbortController();
    setLoading(true); setError(null);
    void session.refreshProfile(abort.signal).catch(failure => {
      if (!abort.signal.aborted) setError(errorMessage(failure));
    }).finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [session]));

  async function update(patch: { nickname?: string; save_history?: boolean }) {
    if (flight.current) return;
    if (patch.nickname !== undefined) { const invalid = nicknameError(patch.nickname); if (invalid) { setError(invalid); return; } }
    flight.current = true; setPending(true); setError(null); setNotice(null);
    try {
      await session.updateProfile(patch);
      if (!alive.current) return;
      setEditing(false); setNickname('');
      setNotice(patch.save_history === false ? '이후 상담은 저장하지 않습니다. 기존 기록은 유지되며 별도로 삭제할 수 있어요.' : '설정을 저장했습니다.');
    } catch (failure) { if (alive.current) setError(errorMessage(failure)); }
    finally { flight.current = false; if (alive.current) setPending(false); }
  }
  function removeAll() {
    if (flight.current) return;
    Alert.alert('전체 상담 기록 삭제', '저장된 모든 상담 대화를 삭제할까요? 복구할 수 없습니다. 상담 기록 저장 동의 설정은 바뀌지 않습니다.', [
      { text: '취소', style: 'cancel' },
      { text: '전체 삭제', style: 'destructive', onPress: () => {
        if (flight.current) return;
        flight.current = true; setPending(true); setError(null); setNotice(null);
        void new HistoryApi(session).removeAll(true).then(response => {
          historyDeleted(null);
          if (alive.current) setNotice(typeof response.deleted === 'number' ? `상담 기록 ${response.deleted}개를 삭제했습니다.` : '상담 기록을 삭제했습니다.');
        }).catch(failure => { if (alive.current) setError(errorMessage(failure)); })
          .finally(() => { flight.current = false; if (alive.current) setPending(false); });
      } },
    ]);
  }
  async function logout() {
    if (flight.current) return;
    flight.current = true; setPending(true);
    try { await session.logout(); }
    catch (failure) { Alert.alert('로그아웃 안내', failure instanceof ApiError && failure.kind === 'storage'
      ? '메모리 로그인 정보는 지웠지만 기기 보안 저장소 삭제를 확인하지 못했습니다. 기기 상태를 확인해 주세요.'
      : '기기의 로그인 정보는 지웠습니다. 네트워크 문제로 서버 로그아웃은 확인하지 못했습니다.'); }
    finally { flight.current = false; if (alive.current) setPending(false); }
  }
  async function withdraw() {
    if (flight.current) return;
    if (!password.trim() || password.length > 72) { setWithdrawError('현재 비밀번호를 입력해 주세요.'); return; }
    flight.current = true; setPending(true); setWithdrawError(null);
    try {
      await new AccountActions(session).withdraw(password);
      Alert.alert('회원 탈퇴 완료', '계정 탈퇴와 기기 로그아웃을 완료했습니다.');
    } catch (failure) {
      if (session.getSnapshot().status === 'anonymous') Alert.alert('계정 처리 안내', errorMessage(failure));
      else if (alive.current) setWithdrawError(errorMessage(failure));
    } finally { flight.current = false; if (alive.current) { setPending(false); setPassword(''); } }
  }

  return <Screen>
    <Header title="설정" />
    <View style={styles.profile}>
      <View style={styles.avatar}><Text style={styles.avatarText}>{(user?.nickname || user?.login_id || '?').slice(0, 1).toUpperCase()}</Text></View>
      <View style={styles.profileText}><Text style={styles.loginId}>{user?.login_id}</Text><Text style={styles.nickname}>{user?.nickname}</Text></View>
      <Pressable accessibilityRole="button" disabled={pending || loading} style={styles.edit} onPress={() => { setNickname(user?.nickname ?? ''); setEditing(value => !value); setError(null); }}><Text style={styles.link}>{editing ? '취소' : '수정'}</Text></Pressable>
    </View>
    {loading ? <ActivityIndicator color={colors.primary} accessibilityLabel="회원 정보 불러오는 중" /> : null}
    {editing ? <View style={styles.editor}>
      <Field label="닉네임" value={nickname} maxLength={24} onChangeText={setNickname} editable={!pending} hint="2~12자" />
      <Button title="닉네임 저장" loading={pending} onPress={() => { void update({ nickname }); }} />
    </View> : null}
    <Message>{error}</Message><Message success>{notice}</Message>
    <Section title="상담 데이터">
      <View style={styles.toggleRow}>
        <View style={styles.toggleText}><Text style={styles.rowTitle}>상담 기록 저장</Text><Text style={styles.caption}>끄면 이후 상담 내용은 저장하지 않아요.{`\n`}기존 기록은 별도로 삭제할 수 있어요.</Text></View>
        <Switch accessibilityLabel="상담 기록 저장 동의" value={user?.save_history ?? false} disabled={pending || loading || !user}
          trackColor={{ false: colors.border, true: colors.primary }} onValueChange={value => { void update({ save_history: value }); }} />
      </View>
      <SettingRow label="내 신고 내역" onPress={() => router.push('./reports')} disabled={pending} />
      <SettingRow label="전체 상담 기록 삭제" danger onPress={removeAll} disabled={pending} />
    </Section>
    <Section title="계정">
      <SettingRow label="비밀번호 변경" onPress={() => router.push('./password')} disabled={pending} />
      <SettingRow label="이용약관 및 개인정보 안내" onPress={() => setLegal(true)} disabled={pending} />
      <SettingRow label="로그아웃" onPress={() => { void logout(); }} disabled={pending} />
    </Section>
    <Pressable accessibilityRole="button" disabled={pending} style={styles.withdrawLink} onPress={() => { setPassword(''); setWithdrawError(null); setWithdrawal(true); }}><Text style={styles.caption}>회원 탈퇴</Text></Pressable>
    <Modal visible={legal} animationType="slide" presentationStyle="pageSheet" onRequestClose={() => setLegal(false)}>
      <SafeAreaView style={styles.safe}><View style={styles.modalHeader}><Header title="이용약관 및 개인정보 안내" onBack={() => setLegal(false)} /></View>
        <ScrollView contentContainerStyle={styles.legalContent}><Text style={styles.legalNotice}>{agreementNotice}</Text>
          {agreementItems.map(item => <View key={item.key} style={styles.legalItem}><Text style={styles.rowTitle}>{item.label}</Text><Text style={styles.body}>{item.summary}</Text></View>)}
          <View style={styles.legalItem}><Text style={styles.rowTitle}>상담 기록 저장</Text><Text style={styles.body}>{historySummary}</Text></View>
        </ScrollView></SafeAreaView>
    </Modal>
    <Modal visible={withdrawal} transparent animationType="slide" onRequestClose={() => { if (!pending) { setWithdrawal(false); setPassword(''); } }}>
      <SafeAreaProvider><KeyboardAvoidingView style={styles.overlay} behavior={Platform.OS === 'ios' ? 'padding' : 'height'}>
        <Pressable accessibilityRole="button" accessibilityLabel="탈퇴 취소" disabled={pending} style={StyleSheet.absoluteFill} onPress={() => { setWithdrawal(false); setPassword(''); }} />
        <SafeAreaView edges={['bottom']} style={styles.sheet} accessibilityViewIsModal>
          <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={styles.sheetContent}>
            <View style={styles.handle} /><View style={styles.warningIcon}><Text style={styles.warningMark}>!</Text></View>
            <Text style={styles.sheetTitle}>정말 탈퇴할까요?</Text>
            <Text style={styles.body}>상담 대화와 개인정보를 정리하고 계정을 탈퇴합니다. 검사 결과와 신고는 회원 연결을 해제한 상태로 유지됩니다. 탈퇴한 아이디는 다시 사용할 수 없습니다.</Text>
            <PasswordField label="현재 비밀번호" value={password} onChangeText={value => { setPassword(value); setWithdrawError(null); }} maxLength={72} editable={!pending} autoComplete="off" textContentType="none" />
            <Message>{withdrawError}</Message>
            <View style={styles.actions}>
              <View style={styles.action}><Button title="취소" secondary disabled={pending} onPress={() => { setWithdrawal(false); setPassword(''); }} /></View>
              <Pressable accessibilityRole="button" accessibilityLabel="회원 탈퇴 확인" accessibilityState={{ disabled: pending, busy: pending }} disabled={pending} onPress={() => { void withdraw(); }} style={styles.destructive}>
                {pending ? <ActivityIndicator color={colors.background} /> : <Text style={styles.destructiveText}>탈퇴하기</Text>}
              </Pressable>
            </View>
          </ScrollView>
        </SafeAreaView>
      </KeyboardAvoidingView></SafeAreaProvider>
    </Modal>
  </Screen>;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return <View style={styles.section}><Text accessibilityRole="header" style={styles.sectionTitle}>{title}</Text><View style={styles.group}>{children}</View></View>;
}
function SettingRow({ label, onPress, danger, disabled }: { label: string; onPress: () => void; danger?: boolean; disabled?: boolean }) {
  return <Pressable accessibilityRole="button" disabled={disabled} onPress={onPress} style={styles.row}><Text style={[styles.rowTitle, danger && styles.danger]}>{label}</Text><Text style={styles.chevron}>›</Text></Pressable>;
}
const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  profile: { borderWidth: 1, borderColor: colors.border, borderRadius: radius.card, padding: space.lg, flexDirection: 'row', alignItems: 'center', gap: space.md, marginTop: space.sm, marginBottom: space.md },
  avatar: { width: 42, height: 42, borderRadius: 21, backgroundColor: colors.primarySoft, justifyContent: 'center', alignItems: 'center' }, avatarText: { color: colors.primary, fontSize: 18, fontWeight: '700' }, profileText: { flex: 1 }, loginId: { color: colors.text, fontSize: 15, fontWeight: '700' }, nickname: { color: colors.secondary, fontSize: 13, marginTop: space.xs }, edit: { minHeight: 44, minWidth: 44, justifyContent: 'center', alignItems: 'flex-end' }, link: { color: colors.primary, fontSize: 13 }, editor: { marginTop: space.sm },
  section: { marginTop: space.xl }, sectionTitle: { color: colors.secondary, fontSize: 12, fontWeight: '600', marginBottom: space.sm }, group: { borderWidth: 1, borderColor: colors.border, borderRadius: radius.card, overflow: 'hidden' },
  toggleRow: { flexDirection: 'row', alignItems: 'center', padding: space.lg, gap: space.sm }, toggleText: { flex: 1, gap: space.xs }, row: { minHeight: 56, paddingHorizontal: space.lg, paddingVertical: space.sm, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.sm, borderTopWidth: StyleSheet.hairlineWidth, borderColor: colors.border }, rowTitle: { color: colors.text, fontSize: 14, lineHeight: 22, fontWeight: '500', flexShrink: 1 }, chevron: { color: colors.muted, fontSize: 24 }, caption: { color: colors.secondary, fontSize: 11, lineHeight: 18 }, danger: { color: colors.danger },
  withdrawLink: { minHeight: 56, justifyContent: 'center', alignItems: 'center', marginTop: space.lg }, modalHeader: { paddingHorizontal: space.xl }, legalContent: { padding: space.xl, width: '100%', maxWidth: 600, alignSelf: 'center' }, legalNotice: { fontSize: 13, lineHeight: 21, color: colors.warning, marginBottom: space.lg }, legalItem: { gap: space.sm, marginBottom: space.xl }, body: { color: colors.secondary, fontSize: fontSize.body, lineHeight: 22 },
  overlay: { flex: 1, backgroundColor: '#00000055', justifyContent: 'flex-end' }, sheet: { backgroundColor: colors.background, width: '100%', maxWidth: 600, alignSelf: 'center', maxHeight: '90%', borderTopLeftRadius: 24, borderTopRightRadius: 24 }, sheetContent: { paddingHorizontal: space.xl, paddingBottom: space.xl, gap: space.md }, handle: { width: 40, height: 4, borderRadius: 2, backgroundColor: colors.border, marginTop: space.md, alignSelf: 'center' }, warningIcon: { width: 48, height: 48, borderRadius: 24, backgroundColor: colors.dangerSoft, justifyContent: 'center', alignItems: 'center', alignSelf: 'center', marginTop: space.sm }, warningMark: { color: colors.danger, fontSize: 26, fontWeight: '700' }, sheetTitle: { fontSize: 20, fontWeight: '700', lineHeight: 30, textAlign: 'center', color: colors.text }, actions: { flexDirection: 'row', gap: space.md }, action: { flex: 1 }, destructive: { flex: 1, minHeight: 52, borderRadius: radius.button, backgroundColor: colors.danger, justifyContent: 'center', alignItems: 'center', padding: space.md }, destructiveText: { color: colors.background, fontSize: 16, fontWeight: '700' },
});
