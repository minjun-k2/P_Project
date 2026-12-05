import { useCallback, useState, useSyncExternalStore } from 'react';
import { ActivityIndicator, AppState, Pressable, StyleSheet, Text, View } from 'react-native';
import { useFocusEffect } from 'expo-router';
import { ReportsApi, reportStatusLabels, shortReportLabels } from '@/api/reports';
import type { ReportRecord } from '@/api/reports';
import { useAuth } from '@/auth/auth-context';
import { Screen } from '@/components/screen';
import { Button, Header, Message } from '@/components/ui';
import { ReportsStore } from '@/features/reports/report-store';
import { colors, space } from '@/theme/tokens';

export default function ReportsScreen() {
  const { session } = useAuth();
  const [store] = useState(() => new ReportsStore(new ReportsApi(session)));
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
  useFocusEffect(useCallback(() => {
    if (AppState.currentState === 'active' || AppState.currentState === null) void store.load();
    const listener = AppState.addEventListener('change', next => {
      if (next === 'active') void store.load(); else store.close();
    });
    return () => { listener.remove(); store.close(); };
  }, [store]));
  const selected = state.selected;
  return <Screen fixedHeader={<Header title={selected ? '신고 상세' : '내 신고 내역'} onBack={selected ? () => store.back() : undefined} />}>
    <View style={styles.content}>
      {selected ? <>
        <RecordCard row={selected} />
        <View style={styles.card}>
          <Text style={styles.title}>신고 대상</Text><Text selectable style={styles.body}>{selected.check_id} · {selected.sentence_index === null ? '답변 전체 · 응급 안내' : `문장 ${selected.sentence_index + 1}`}</Text>
          <Text style={styles.body}>{selected.source_type === 'PASTE' ? '외부 AI 답변 붙여넣기 검사' : '건강 상담 검사'}</Text>
          <Text style={styles.body}>{selected.report_id}</Text>
          {selected.target_deleted ? <Text style={styles.caption}>검사 기록이 삭제되어 원문과 신고 설명을 제공하지 않습니다. 신고 유형과 실제 처리 상태만 유지됩니다.</Text> : null}
          <Text style={styles.title}>현재 처리 상태</Text><Text style={styles.status}>{reportStatusLabels[selected.status]}</Text>
          {selected.review ? <Text style={styles.caption}>실제 검수 기록: {selected.review.decision === 'ACCEPT' ? '채택' : '기각'} · {new Date(selected.review.reviewed_at).toLocaleString('ko-KR')}</Text>
            : <Text style={styles.caption}>관리자 검수 기록이 아직 없습니다.</Text>}
          <Text style={styles.caption}>채택은 학습 반영이나 모델 교체 완료를 의미하지 않습니다.</Text>
        </View>
        <Button secondary title="처리 상태 다시 조회" disabled={state.loading} onPress={() => { void store.detail(selected.report_id); }} />
      </> : <>
        {state.page >= 0 ? <Text style={styles.description}>접수된 신고 {state.total}건</Text> : null}
        {state.rows.map(row => <Pressable key={row.report_id} accessibilityRole="button" disabled={state.loading}
          accessibilityLabel={`${row.session_title}, ${shortReportLabels[row.type]}, ${reportStatusLabels[row.status]}, 상세 보기`}
          onPress={() => { void store.detail(row.report_id); }}><RecordCard row={row} /></Pressable>)}
        {!state.loading && !state.error && state.page >= 0 && !state.rows.length ? <View style={styles.card}>
          <Text style={styles.title}>접수된 신고가 없습니다.</Text><Text style={styles.caption}>검사 결과의 신고 버튼에서 의견을 보낼 수 있어요.</Text>
        </View> : null}
        <Button secondary title="신고 내역 새로고침" disabled={state.loading} onPress={() => { void store.load(); }} />
        {state.rows.length < state.total ? <Button secondary title="더 불러오기" disabled={state.loading} onPress={() => { void store.load(state.page + 1); }} /> : null}
      </>}
      {state.loading ? <ActivityIndicator color={colors.primary} /> : null}
      <Message>{state.error}</Message>
      <Text style={styles.caption}>신고는 접수·수집됩니다. 전문가 검수 및 학습 반영은 이후 단계입니다. 표시된 처리 상태는 서버 기록을 따릅니다.</Text>
      <Text style={styles.caption}>상담 기록 저장 설정과 기존 기록 삭제는 별개입니다. 기록을 삭제하면 신고 설명도 지우며, 탈퇴 시 신고자 연결을 해제합니다. 신고 보관 기간은 아직 확정되지 않았습니다.</Text>
    </View>
  </Screen>;
}

function RecordCard({ row }: { row: ReportRecord }) {
  return <View style={styles.card}>
    <View style={styles.row}><Text style={styles.title}>{row.session_title}</Text><Text style={styles.status}>{reportStatusLabels[row.status]}</Text></View>
    <Text style={styles.caption}>{shortReportLabels[row.type]} · {new Date(row.created_at).toLocaleDateString('ko-KR')}</Text>
    {row.content ? <View style={styles.reason}><Text selectable style={styles.caption}>{row.content}</Text></View>
      : <Text style={styles.caption}>{row.target_deleted ? '기록 삭제로 설명이 제거되었습니다.' : '추가 설명 없이 접수한 신고입니다.'}</Text>}
  </View>;
}
const styles = StyleSheet.create({
  content: { gap: 14, paddingTop: 10, paddingBottom: space.lg }, description: { color: colors.secondary, fontSize: 13, lineHeight: 20 },
  card: { borderWidth: 1, borderColor: colors.border, borderRadius: 14, padding: 14, gap: 8 },
  row: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 },
  title: { flexShrink: 1, color: colors.text, fontSize: 15, lineHeight: 23, fontWeight: '700' },
  status: { color: colors.primary, fontSize: 12, lineHeight: 18 }, body: { color: colors.text, fontSize: 14, lineHeight: 21 },
  caption: { color: colors.secondary, fontSize: 12, lineHeight: 18 }, reason: { padding: 12, borderRadius: 14, backgroundColor: colors.input },
});
