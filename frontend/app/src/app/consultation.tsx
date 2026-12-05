import { useEffect, useRef, useState } from 'react';
import type { ComponentRef } from 'react';
import {
  ActivityIndicator, Alert, Keyboard, KeyboardAvoidingView, Modal, Platform, Pressable,
  ScrollView, StyleSheet, Text, TextInput, View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { router } from 'expo-router';

import { ApiError, errorMessage } from '@/api/client';
import { useAuth } from '@/auth/auth-context';
import { Header } from '@/components/ui';
import type { SavedSession } from '@/api/history';
import { questionError } from '@/features/consultation/conversation';
import { call119, ChatTurnView, EmergencyBanner, EmergencyDetail, EvidenceDetail } from '@/features/consultation/result-components';
import type { DetailSelection } from '@/features/consultation/result-components';
import { useConversation } from '@/features/consultation/use-conversation';
import { onHistoryDeleted } from '@/features/history/events';
import { HistoryPanel } from '@/features/history/history-panel';
import { ReportSheet } from '@/features/reports/report-sheet';
import { colors, fontSize, space } from '@/theme/tokens';

const examples = ['뇌졸중의 주요 증상이 궁금해요.', '심근경색과 협심증은 어떻게 다른가요?'];

export default function ConsultationScreen() {
  const { session, user } = useAuth();
  const { conversation, turns, sessionId, title, loadingHistory, emergency, busy, error, blockedUntil } = useConversation();
  const [draft, setDraft] = useState('');
  const [inputError, setInputError] = useState<string | null>(null);
  const [menu, setMenu] = useState(false);
  const [detail, setDetail] = useState<DetailSelection | null>(null);
  const [reportId, setReportId] = useState<string | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);
  const [clock, setClock] = useState(Date.now());
  const logoutFlight = useRef(false);
  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  const input = useRef<ComponentRef<typeof TextInput>>(null);
  const nearBottom = useRef(true);
  const count = Array.from(draft).length;
  const cooldown = Math.max(0, Math.ceil((blockedUntil - clock) / 1000));
  const disabled = busy || loggingOut || cooldown > 0;
  // Keep an open detail sheet synchronized with delayed TRIAGE/ANSWER responses.
  const detailView = detail ? turns.find(turn => turn.result?.checkId === detail.view.checkId)?.result ?? detail.view : null;

  useEffect(() => {
    if (blockedUntil <= Date.now()) return;
    setClock(Date.now());
    const timer = setInterval(() => {
      const now = Date.now();
      setClock(now);
      if (now >= blockedUntil) clearInterval(timer);
    }, 1000);
    return () => clearInterval(timer);
  }, [blockedUntil]);
  useEffect(() => {
    const listener = Keyboard.addListener('keyboardDidShow', () => {
      nearBottom.current = true;
      scroll.current?.scrollToEnd({ animated: true });
    });
    return () => listener.remove();
  }, []);
  useEffect(() => onHistoryDeleted(id => {
    if (sessionId !== null && (id === null || id === sessionId)
      || turns.some(turn => turn.storedSessionId !== undefined && (id === null || id === turn.storedSessionId))) {
      setDraft(''); setDetail(null); setInputError(null);
    }
  }), [sessionId, turns]);

  function send() {
    if (disabled) return;
    const invalid = questionError(draft);
    setInputError(invalid);
    if (invalid) return;
    const question = draft;
    setDraft('');
    nearBottom.current = true;
    void conversation.send(question).then(started => { if (!started) setDraft(value => value || question); });
  }

  function newConversation() {
    const start = () => {
      conversation.newConversation();
      setDraft(''); setInputError(null); setDetail(null); setMenu(false);
      nearBottom.current = true;
      scroll.current?.scrollTo({ y: 0, animated: false });
    };
    if (!turns.length && !draft) { start(); return; }
    Alert.alert('새 상담 시작', emergency?.level === 'IMMEDIATE_119'
      ? '기존 응급 안내는 계속 유효합니다. 위급하면 119에 연락하세요. 현재 대화를 닫고 새 상담을 시작할까요?'
      : '현재 화면의 대화와 입력 내용을 지우고 새 상담을 시작할까요? 서버에 저장된 기록은 삭제하지 않습니다.', [
      { text: '취소', style: 'cancel' }, { text: '새 상담', onPress: start },
    ]);
  }

  function openSaved(row: SavedSession) {
    if (row.session_id === sessionId && !loadingHistory) { setMenu(false); return; }
    const open = () => {
      setMenu(false); setDraft(''); setDetail(null); setInputError(null); Keyboard.dismiss(); nearBottom.current = true;
      void conversation.openHistory(row.session_id);
    };
    if (!turns.length && !draft) { open(); return; }
    Alert.alert('상담 기록 열기', '현재 화면의 대화와 입력 내용을 닫고 선택한 상담을 불러올까요? 서버에 저장된 기록은 삭제하지 않습니다. 응급 안내는 계속 유효합니다.', [
      { text: '취소', style: 'cancel' }, { text: '불러오기', onPress: open },
    ]);
  }

  async function logout() {
    if (logoutFlight.current) return;
    logoutFlight.current = true;
    setLoggingOut(true);
    setMenu(false);
    setDraft('');
    conversation.pause();
    try { await session.logout(); }
    catch (failure) {
      Alert.alert('로그아웃 안내', failure instanceof ApiError && failure.kind === 'storage'
        ? '메모리의 로그인 정보는 지웠지만 기기 보안 저장소 삭제를 확인하지 못했습니다. 기기 상태를 확인해 주세요.'
        : `${errorMessage(failure)} 기기의 로그인 정보는 삭제했습니다. 서버 로그아웃은 확인하지 못했습니다.`);
    } finally { logoutFlight.current = false; setLoggingOut(false); }
  }

  return <SafeAreaView style={styles.safe}>
    <KeyboardAvoidingView style={styles.flex} behavior={Platform.OS === 'ios' ? 'padding' : 'height'}>
      <View style={styles.header}>
        <Pressable accessibilityRole="button" accessibilityLabel="상담 메뉴 열기" onPress={() => setMenu(true)} style={styles.headerAction}><Text style={styles.menuIcon}>≡</Text></Pressable>
        <Text accessibilityRole="header" numberOfLines={1} style={styles.headerTitle}>{title ?? (turns.length ? '건강 상담' : '새 상담')}</Text>
        <Pressable accessibilityRole="button" accessibilityLabel="새 상담 시작" disabled={loggingOut} onPress={newConversation} style={styles.headerAction}><Text style={styles.plus}>＋</Text></Pressable>
      </View>
      <EmergencyBanner emergency={emergency} compact />
      <ScrollView ref={scroll} style={styles.flex} contentContainerStyle={styles.scrollContent}
        keyboardShouldPersistTaps="handled" keyboardDismissMode="on-drag" scrollEventThrottle={100}
        onScroll={event => {
          const { contentOffset, contentSize, layoutMeasurement } = event.nativeEvent;
          nearBottom.current = contentSize.height - layoutMeasurement.height - contentOffset.y < 100;
        }}
        onContentSizeChange={() => { if (nearBottom.current && turns.length) scroll.current?.scrollToEnd({ animated: true }); }}
        onLayout={() => { if (nearBottom.current && turns.length) scroll.current?.scrollToEnd({ animated: true }); }}>
        <View style={styles.column}>
          {loadingHistory ? <View style={styles.loading}><ActivityIndicator color={colors.primary} /><Text style={styles.caption}>이전 대화와 검사 상태를 불러오는 중이에요.</Text></View> : null}
          {!turns.length && !loadingHistory ? <View style={styles.intro}>
            <View style={styles.logo}><Text style={styles.logoText}>AI</Text></View>
            <Text accessibilityRole="header" style={styles.title}>무엇이 궁금하세요?</Text>
            <Text style={styles.body}>건강 질문에 답변하고, 위험 표현과 근거를 함께 확인해 드려요.</Text>
            <View style={styles.scope}>
              <Text style={styles.scopeTitle}>심뇌혈관 7개 질환 집중 검사</Text>
              <Text style={styles.caption}>다른 건강 질문도 가능해요. 검사 범위는 제한됩니다.</Text>
              <Text style={styles.small}>뇌졸중 · 뇌경색 · 뇌출혈 · 급성 심근경색증 · 협심증 · 불안정형 협심증 · 허혈성 심질환</Text>
            </View>
            <Pressable accessibilityRole="button" accessibilityLabel="응급 증상이 있으면 119에 전화하기" onPress={() => { void call119(); }} style={styles.emergencyHint}>
              <Text style={styles.emergencyText}>응급 증상이 있다면 바로 119</Text>
            </Pressable>
            {examples.map(example => <Pressable key={example} accessibilityRole="button" accessibilityLabel={`${example} 입력하기`}
              onPress={() => { setDraft(example); setInputError(null); input.current?.focus(); }} style={styles.example}><Text style={styles.exampleText}>{example}</Text></Pressable>)}
            <Text style={styles.caption}>질문 전송 후 답변 생성과 검사 상태를 확인할 수 있어요. 검사되지 않은 답변은 안전을 보장하지 않습니다.</Text>
          </View> : <>
            <Text style={styles.historyNotice}>{!user?.save_history ? '상담 내용 저장 미동의 · 이후 질문은 저장하지 않습니다. 이전에 저장한 기록은 별도 삭제 전까지 유지됩니다.'
              : sessionId !== null ? '개인정보를 가린 질문만 상담 기록에 저장합니다.' : '서버 응답에 따라 상담 기록 저장 여부가 결정됩니다.'}</Text>
            {turns.map(turn => <ChatTurnView key={turn.id} turn={turn} busy={busy} conversationEmergency={emergency} onReport={id => { Keyboard.dismiss(); setReportId(id); }} onRefresh={() => { void conversation.refresh(turn.id); }}
              onDetail={selection => { Keyboard.dismiss(); setDetail(selection); }} />)}
          </>}
        </View>
      </ScrollView>
      <View style={styles.composer}>
        <View style={styles.column}>
          {inputError || error ? <Text accessibilityRole="alert" style={styles.error}>{inputError || error}</Text> : null}
          {cooldown > 0 ? <Text accessibilityLiveRegion="polite" style={styles.error}>{cooldown}초 후 다시 보낼 수 있어요.</Text> : null}
          <View style={styles.inputRow}>
            <TextInput ref={input} accessibilityLabel="건강 질문" value={draft} multiline maxLength={2000}
              onChangeText={value => { setDraft(value); setInputError(null); }} editable={!loggingOut}
              placeholder={busy ? '결과를 확인하는 중이에요' : '건강 질문을 입력하세요'} placeholderTextColor={colors.muted}
              autoComplete="off" autoCorrect={false} spellCheck={false} textContentType="none" style={styles.input} />
            <Pressable accessibilityRole="button" accessibilityLabel="질문 전송" accessibilityState={{ disabled: disabled || !draft.trim() || count > 1000, busy }}
              disabled={disabled || !draft.trim() || count > 1000} onPress={send}
              style={[styles.send, (disabled || !draft.trim() || count > 1000) && styles.sendDisabled]}><Text style={styles.sendArrow}>↑</Text></Pressable>
          </View>
          {draft.length ? <Text style={[styles.counter, count > 1000 && styles.error]}>{count}/1,000자</Text> : null}
          <Text style={styles.disclaimer}>의료진의 진단·처방을 대신하지 않아요. · 응급하면 바로 119</Text>
        </View>
      </View>
    </KeyboardAvoidingView>
    <HistoryPanel visible={menu} selectedId={sessionId} onClose={() => setMenu(false)} onNew={newConversation} onSelect={openSaved}
      onPaste={() => { setMenu(false); Keyboard.dismiss(); router.push('./paste'); }}
      onReports={() => { setMenu(false); Keyboard.dismiss(); router.push('./reports'); }}
      onSettings={() => { setMenu(false); Keyboard.dismiss(); router.push('./settings'); }} onLogout={() => { void logout(); }} loggingOut={loggingOut} />
    <Modal visible={detail !== null} animationType="slide" presentationStyle="pageSheet" onRequestClose={() => setDetail(null)}>
      <SafeAreaView style={styles.safe}>
        <View style={styles.detailHeader}><Header title={detail?.kind === 'emergency' ? '응급 확률 상세' : '검사 근거'} onBack={() => setDetail(null)} /></View>
        <EmergencyBanner emergency={emergency} compact />
        <ScrollView contentContainerStyle={styles.detailContent}>
          <View style={styles.column}>{detail?.kind === 'emergency' && detailView ? <EmergencyDetail view={detailView} />
            : detail?.kind === 'evidence' && detailView ? <EvidenceDetail view={detailView} sentenceId={detail.sentenceId} /> : null}</View>
        </ScrollView>
      </SafeAreaView>
    </Modal>
    <ReportSheet checkId={reportId} onClose={() => setReportId(null)} emergency={emergency} />
  </SafeAreaView>;
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  flex: { flex: 1 },
  header: { minHeight: 50, paddingHorizontal: space.sm, flexDirection: 'row', alignItems: 'center' },
  headerAction: { minWidth: 44, minHeight: 44, justifyContent: 'center', alignItems: 'center' },
  menuIcon: { color: colors.text, fontSize: 26, lineHeight: 30 },
  plus: { color: colors.text, fontSize: 28, lineHeight: 32 },
  headerTitle: { flex: 1, textAlign: 'center', fontSize: 18, lineHeight: 27, fontWeight: '700', color: colors.text },
  scrollContent: { flexGrow: 1, paddingHorizontal: space.lg, paddingTop: 10, paddingBottom: space.lg },
  column: { width: '100%', maxWidth: 600, alignSelf: 'center' },
  intro: { gap: space.md },
  logo: { width: 56, height: 53, borderRadius: 16, backgroundColor: colors.primarySoft, alignItems: 'center', justifyContent: 'center' },
  logoText: { color: colors.primary, fontSize: 19, lineHeight: 29, fontWeight: '700' },
  title: { fontSize: 22, lineHeight: 33, fontWeight: '700', color: colors.text },
  body: { fontSize: fontSize.body, lineHeight: 21, color: colors.secondary },
  caption: { fontSize: fontSize.label, lineHeight: 19, color: colors.secondary },
  small: { fontSize: fontSize.caption, lineHeight: 17, color: colors.secondary },
  scope: { padding: 14, gap: space.xs, backgroundColor: colors.primarySoft, borderRadius: 16 },
  scopeTitle: { color: colors.primary, fontSize: 13, lineHeight: 20, fontWeight: '700' },
  emergencyHint: { padding: space.md, minHeight: 44, borderRadius: 16, backgroundColor: colors.dangerSoft, justifyContent: 'center' },
  emergencyText: { color: colors.danger, fontSize: 13, lineHeight: 20, fontWeight: '700' },
  example: { minHeight: 49, borderWidth: 1, borderColor: colors.border, borderRadius: 16, padding: 14, justifyContent: 'center' },
  exampleText: { color: colors.text, fontSize: fontSize.body, lineHeight: 21 },
  historyNotice: { color: colors.secondary, fontSize: fontSize.caption, lineHeight: 18, marginBottom: space.md },
  composer: { borderTopWidth: 1, borderColor: colors.border, paddingHorizontal: space.md, paddingTop: space.sm, paddingBottom: space.xs, backgroundColor: colors.background },
  inputRow: { backgroundColor: colors.input, borderRadius: 24, flexDirection: 'row', alignItems: 'flex-end', padding: space.xs, gap: space.xs },
  input: { flex: 1, minWidth: 0, minHeight: 44, maxHeight: 120, paddingHorizontal: space.md, paddingVertical: space.md, fontSize: fontSize.body, lineHeight: 21, color: colors.text, textAlignVertical: 'top' },
  send: { minWidth: 44, minHeight: 44, borderRadius: 22, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.primary },
  sendDisabled: { backgroundColor: '#C5D0DD' },
  sendArrow: { color: colors.background, fontSize: 26, lineHeight: 30, fontWeight: '600' },
  disclaimer: { color: colors.muted, fontSize: 10, lineHeight: 16, textAlign: 'center', marginTop: space.xs },
  counter: { fontSize: fontSize.caption, color: colors.secondary, textAlign: 'right', marginTop: space.xs },
  error: { fontSize: fontSize.label, color: colors.danger, lineHeight: 19, marginBottom: space.xs },
  loading: { paddingVertical: space.lg, gap: space.sm, alignItems: 'center' },
  detailHeader: { paddingHorizontal: space.lg },
  detailContent: { padding: space.lg },
});
