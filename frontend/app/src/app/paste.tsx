import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { ComponentRef } from 'react';
import { ActivityIndicator, Alert, AppState, Keyboard, Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useFocusEffect } from 'expo-router';

import { PasteApi, pasteInputError } from '@/api/paste';
import type { PasteRecord } from '@/api/paste';
import { errorMessage } from '@/api/client';
import { useAuth } from '@/auth/auth-context';
import { Screen } from '@/components/screen';
import { Button, Field, Header, Message, TextLink } from '@/components/ui';
import { PasteFlow } from '@/features/consultation/paste-flow';
import { ChatTurnView, EmergencyBanner, EmergencyDetail, EvidenceDetail } from '@/features/consultation/result-components';
import type { DetailSelection } from '@/features/consultation/result-components';
import { ReportSheet } from '@/features/reports/report-sheet';
import { colors, fontSize, space } from '@/theme/tokens';

const statusLabels: Record<string, string> = { DONE: '처리 완료', RUNNING: '처리 중', QUEUED: '검사 대기', FAILED: '검사 불가', TIMEOUT: '검사 불가' };

export default function PasteScreen() {
  const { session, user } = useAuth();
  const [api] = useState(() => new PasteApi(session));
  const [flow] = useState(() => new PasteFlow(api));
  const chat = flow.conversation;
  const state = useSyncExternalStore(chat.subscribe, chat.getSnapshot, chat.getSnapshot);
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState('');
  const [source, setSource] = useState('');
  const [invalid, setInvalid] = useState<string | null>(null);
  const [detail, setDetail] = useState<DetailSelection | null>(null);
  const [reportId, setReportId] = useState<string | null>(null);
  const [history, setHistory] = useState(false);
  const [records, setRecords] = useState<PasteRecord[]>([]);
  const [page, setPage] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [mutating, setMutating] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const read = useRef<AbortController | null>(null);
  const epoch = useRef(0);
  const mutationFlight = useRef(false);
  const submitting = useRef(false);
  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  const detailView = detail ? state.turns.find(t => t.result?.checkId === detail.view.checkId)?.result ?? detail.view : null;

  useFocusEffect(useCallback(() => {
    if (AppState.currentState === 'active' || AppState.currentState === null) chat.resume();
    const listener = AppState.addEventListener('change', next => {
      if (next === 'active') chat.resume();
      else { chat.pause(); read.current?.abort(); ++epoch.current; setLoading(false); }
    });
    return () => {
      listener.remove(); chat.pause(); read.current?.abort(); ++epoch.current;
      setQuestion(''); setAnswer(''); setSource(''); setRecords([]); setHistory(false); setLoading(false);
    };
  }, [chat]));
  useEffect(() => () => chat.dispose(), [chat]);

  async function load(nextPage = 0) {
    read.current?.abort(); const version = ++epoch.current;
    const abort = new AbortController(); read.current = abort;
    setLoading(true); setHistoryError(null); setHistory(true);
    try {
      const data = await api.list(nextPage, 20, abort.signal);
      if (version !== epoch.current) return;
      setRecords(previous => nextPage === 0 ? data.checks : [...previous, ...data.checks].filter((row, index, all) => all.findIndex(r => r.check_id === row.check_id) === index));
      setPage(nextPage); setHasMore(data.checks.length === 20);
    } catch (failure) { if (version === epoch.current) setHistoryError(errorMessage(failure)); }
    finally { if (version === epoch.current) setLoading(false); }
  }

  function remove(id: string | null) {
    Alert.alert(id ? '붙여넣기 검사 기록 삭제' : '전체 붙여넣기 기록 삭제', '질문·답변과 개인 연결을 제거하고 진행 중인 검사를 중단합니다. 상담 기록은 별도로 유지됩니다.', [
      { text: '취소', style: 'cancel' }, { text: '삭제', style: 'destructive', onPress: () => {
        if (mutationFlight.current) return;
        mutationFlight.current = true; setMutating(true); setHistoryError(null);
        const version = epoch.current;
        void (id ? api.remove(id) : api.removeAll(true)).then(async () => {
          if (version !== epoch.current) return;
          if (!id || chat.getSnapshot().turns.some(turn => turn.checkId === id)) { chat.newConversation(true); setDetail(null); }
          await load();
        }).catch(failure => { if (version === epoch.current) setHistoryError(errorMessage(failure)); })
          .finally(() => { mutationFlight.current = false; setMutating(false); });
      } },
    ]);
  }

  function submit() {
    if (submitting.current || state.busy || mutating) return;
    const input = { question, answer, source_ai: source };
    const error = pasteInputError(input); setInvalid(error);
    if (error) return;
    const version = epoch.current;
    submitting.current = true; setDetail(null); Keyboard.dismiss();
    void flow.submit(input).then(started => {
      if (started && version === epoch.current) { setQuestion(''); setAnswer(''); setSource(''); scroll.current?.scrollToEnd({ animated: true }); }
    }).finally(() => { submitting.current = false; });
  }

  return <>
    <Screen scrollRef={scroll} onContentSizeChange={() => { if (state.turns.length && !answer && !question) scroll.current?.scrollToEnd({ animated: true }); }}
      fixedHeader={<><Header title="답변 붙여넣기 검사" /><EmergencyBanner emergency={state.emergency} compact /></>}>
      <View style={styles.content}>
        <Text style={styles.body}>다른 AI 챗봇이 준 건강 답변을 붙여 넣으면 같은 방식으로 검사해요. GuardRail이 새 답변을 생성하지 않습니다.</Text>
        <View style={styles.notice}><Text style={styles.noticeTitle}>심뇌혈관 7개 질환 집중 검사</Text>
          <Text style={styles.caption}>범위 밖·미검사 결과는 안전 판정이 아닙니다.</Text></View>
        <Field label="내가 한 질문 (선택)" value={question} onChangeText={setQuestion} multiline maxLength={2000}
          placeholder="원래 질문을 입력하세요" hint={`${Array.from(question).length}/1,000자 · 현재 워커에서 모델 검사를 받으려면 질문도 필요해요.`}
          editable={!state.busy} style={styles.question} autoComplete="off" textContentType="none" />
        <Field label="챗봇이 준 답변 (필수)" value={answer} onChangeText={setAnswer} multiline maxLength={10002}
          placeholder="검사할 AI 답변을 여기에 붙여 넣으세요." hint={`${Array.from(answer).length}/5,000자 · 입력창을 길게 눌러 시스템 붙여넣기를 사용하세요.`}
          editable={!state.busy} style={styles.answer} autoComplete="off" textContentType="none" />
        <Field label="답변을 만든 AI 이름 (선택)" value={source} onChangeText={setSource} maxLength={100} editable={!state.busy} hint="최대 50자" />
        <Text style={styles.caption}>개인정보는 가린 뒤 검사해요. 정규식 가림에는 미탐지 가능성이 있으므로 실제 개인정보는 입력하지 마세요.</Text>
        <Text style={styles.caption}>{user?.save_history ? '저장 동의가 켜져 있어 마스킹된 붙여넣기 검사 기록을 저장합니다.'
          : '저장 미동의 상태입니다. 질문·답변은 영구 저장하지 않으며 결과 재조회는 서버의 임시 보관 시간 내에서만 가능합니다.'}</Text>
        <Message>{invalid ?? state.error}</Message>
        <Button title="검사하기" onPress={submit} loading={state.busy} disabled={mutating || !answer.trim()} />
        <TextLink label="붙여넣기 검사 기록" disabled={mutating} onPress={() => { void load(); }} />
        {history ? <View style={styles.history}>
          <Text accessibilityRole="header" style={styles.noticeTitle}>붙여넣기 검사 기록</Text>
          <Text style={styles.caption}>상담 대화와 별도로 관리합니다. 저장 동의를 끄더라도 기존 기록은 직접 삭제하기 전까지 남습니다.</Text>
          {records.map(row => <View key={row.check_id} style={styles.record}>
            <Pressable accessibilityRole="button" disabled={state.busy || mutating} style={styles.recordMain} onPress={() => { setDetail(null); void chat.openCheck(row.check_id); }}>
              <Text numberOfLines={2} style={styles.body}>{row.question ?? '질문 없이 입력한 답변'}</Text>
              <Text style={styles.caption}>{row.source_ai ?? '외부 AI'} · {statusLabels[row.status] ?? '상태 확인 필요'} · {new Date(row.requested_at).toLocaleDateString('ko-KR')}</Text>
            </Pressable>
            <Pressable accessibilityRole="button" accessibilityLabel="붙여넣기 검사 기록 삭제" disabled={mutating} onPress={() => remove(row.check_id)} style={styles.delete}><Text style={styles.error}>삭제</Text></Pressable>
          </View>)}
          {!loading && !records.length ? <Text style={styles.caption}>저장된 붙여넣기 검사 기록이 없습니다.</Text> : null}
          <Message>{historyError}</Message>
          {loading ? <ActivityIndicator color={colors.primary} /> : null}
          {hasMore ? <Button secondary title="기록 더 불러오기" disabled={loading || mutating} onPress={() => { void load(page + 1); }} /> : null}
          <Button secondary title="전체 붙여넣기 기록 삭제" disabled={loading || mutating} onPress={() => remove(null)} />
        </View> : null}
        {state.turns.map(turn => <ChatTurnView key={turn.id} turn={turn} busy={state.busy} external conversationEmergency={state.emergency} onReport={id => { Keyboard.dismiss(); setReportId(id); }}
          onRefresh={() => { void chat.refresh(turn.id); }} onDetail={selection => { Keyboard.dismiss(); setDetail(selection); }} />)}
      </View>
    </Screen>
    <Modal visible={detail !== null} animationType="slide" presentationStyle="pageSheet" onRequestClose={() => setDetail(null)}>
      <SafeAreaView style={styles.safe}>
        <Header title={detail?.kind === 'emergency' ? '응급 확률 상세' : '검사 근거'} onBack={() => setDetail(null)} />
        <EmergencyBanner emergency={state.emergency} compact />
        <ScrollView contentContainerStyle={styles.modal}>
          {detail?.kind === 'emergency' && detailView ? <EmergencyDetail view={detailView} />
            : detail?.kind === 'evidence' && detailView ? <EvidenceDetail view={detailView} sentenceId={detail.sentenceId} /> : null}
        </ScrollView>
      </SafeAreaView>
    </Modal>
    <ReportSheet checkId={reportId} onClose={() => setReportId(null)} emergency={state.emergency} />
  </>;
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  content: { gap: space.md, paddingTop: space.sm, paddingBottom: space.xl },
  body: { color: colors.text, fontSize: fontSize.body, lineHeight: 22 },
  caption: { color: colors.secondary, fontSize: fontSize.label, lineHeight: 19 },
  notice: { backgroundColor: colors.primarySoft, padding: space.md, borderRadius: 14, gap: space.sm },
  noticeTitle: { color: colors.primary, fontSize: 13, fontWeight: '700', lineHeight: 20 },
  question: { minHeight: 64, maxHeight: 130, textAlignVertical: 'top' },
  answer: { minHeight: 162, maxHeight: 260, textAlignVertical: 'top' },
  history: { paddingVertical: space.md, gap: space.md, borderTopWidth: 1, borderColor: colors.border },
  record: { flexDirection: 'row', gap: space.sm, alignItems: 'center' },
  recordMain: { flex: 1, minHeight: 44, gap: space.xs },
  delete: { minWidth: 44, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  error: { color: colors.danger, fontSize: fontSize.label },
  modal: { padding: space.lg },
});
