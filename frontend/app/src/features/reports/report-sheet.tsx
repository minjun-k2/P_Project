import { useEffect, useState, useSyncExternalStore } from 'react';
import { ActivityIndicator, AppState, KeyboardAvoidingView, Modal, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { router } from 'expo-router';
import { ReportsApi, reportLabels, reportTypes } from '@/api/reports';
import type { EmergencyInfo } from '@/api/emergency';
import { useAuth } from '@/auth/auth-context';
import { Button, Field, Message, TextLink } from '@/components/ui';
import { EmergencyBanner } from '@/features/consultation/result-components';
import { ReportComposer } from './report-store';
import { colors, space } from '@/theme/tokens';

export function ReportSheet({ checkId, onClose, emergency }: { checkId: string | null; onClose: () => void; emergency: EmergencyInfo | null }) {
  const { session } = useAuth();
  const [flow] = useState(() => new ReportComposer(new ReportsApi(session)));
  const state = useSyncExternalStore(flow.subscribe, flow.getSnapshot, flow.getSnapshot);
  const [choosing, setChoosing] = useState(false);
  useEffect(() => {
    setChoosing(false);
    if (checkId) void flow.open(checkId); else flow.close();
    return () => flow.close();
  }, [checkId, flow]);
  useEffect(() => {
    const listener = AppState.addEventListener('change', next => {
      if (next !== 'active' && checkId && !flow.getSnapshot().submitting) onClose();
    });
    return () => listener.remove();
  }, [checkId, flow, onClose]);
  const target = state.options?.targets.find(t => t.sentence_index === state.index);
  const finished = !!state.reportId || state.uncertain || state.duplicate;
  function close() { if (!state.submitting) onClose(); }
  function history() { close(); router.push('/reports'); }
  return <Modal visible={checkId !== null} transparent animationType="slide" onRequestClose={close}>
    <KeyboardAvoidingView style={styles.overlay} behavior={Platform.OS === 'ios' ? 'padding' : 'height'}>
      <Pressable accessibilityRole="button" accessibilityLabel="신고 창 닫기" onPress={close} style={styles.backdrop} disabled={state.submitting} />
      <SafeAreaView edges={['bottom']} style={styles.sheet}>
        <View style={styles.handle} />
        <View style={styles.titleRow}><Text accessibilityRole="header" style={styles.title}>검사 결과가 이상한가요?</Text>
          <Pressable accessibilityRole="button" accessibilityLabel="신고 창 닫기" disabled={state.submitting} onPress={close} style={styles.close}><Text style={styles.closeText}>×</Text></Pressable></View>
        <EmergencyBanner emergency={emergency} compact />
        <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={styles.body}>
          <Text style={styles.caption}>신고 내용을 접수해요. 전문가 검수 및 학습 반영은 이후 단계예요.</Text>
          {state.loading ? <ActivityIndicator color={colors.primary} /> : null}
          {state.options && !finished ? <>
            <Pressable accessibilityRole="button" disabled={state.submitting} onPress={() => setChoosing(v => !v)} style={styles.target}>
              <Text style={styles.label}>{state.options.session_title}</Text>
              <Text style={styles.caption}>{target?.label} · 대상 변경 {choosing ? '▴' : '▾'}</Text>
            </Pressable>
            {choosing ? state.options.targets.map(t => <Pressable key={String(t.sentence_index)} accessibilityRole="radio"
              accessibilityState={{ checked: state.index === t.sentence_index }} disabled={state.submitting}
              onPress={() => { flow.select(t.sentence_index); setChoosing(false); }} style={styles.option}>
              <Text style={styles.label}>{state.index === t.sentence_index ? '● ' : '○ '}{t.label}</Text>
            </Pressable>) : null}
            {target?.evidence_ids.length ? <Text style={styles.caption}>이 문장의 근거 묶음: {target.evidence_ids.join(', ')}</Text> : null}
            {reportTypes.map(type => {
              const available = !!target?.types.includes(type);
              const selected = state.type === type;
              return <Pressable key={type} accessibilityRole="radio" accessibilityState={{ checked: selected, disabled: !available || state.submitting }}
                disabled={!available || state.submitting} onPress={() => flow.choose(type)} style={[styles.option, selected && styles.selected, !available && styles.disabled]}>
                <Text style={[styles.radio, selected && styles.blue]}>{selected ? '●' : '○'}</Text><Text style={styles.optionText}>{reportLabels[type]}</Text>
              </Pressable>;
            })}
            <Text style={styles.caption}>답변 전체 또는 확인된 문장을 선택해 주세요. 실제 판정이 없는 유형은 선택할 수 없어요. 신고가 기존 검사 결과를 바꾸지는 않습니다.</Text>
            <Field label="자세한 내용 (선택)" placeholder="자세한 내용을 적어 주세요. (선택)" value={state.content}
              onChangeText={value => flow.edit(value)} multiline maxLength={1002} autoComplete="off" textContentType="none"
              editable={state.options.content_allowed && !state.submitting} style={styles.input}
              hint={state.options.content_allowed ? `${Array.from(state.content).length}/500자 · 실제 개인정보를 입력하지 마세요.`
                : '저장 미동의 상태입니다. 별도 사유 보관 정책이 정해지기 전까지 추가 설명 없이 대상·유형만 접수합니다.'} />
            <Text style={styles.caption}>설명은 개인정보를 가린 뒤 저장합니다. 자동 가림에는 미탐지 가능성이 있습니다. 상담 원문을 신고에 추가 복사하지 않습니다. 신고 보관 기간은 아직 확정되지 않았습니다.</Text>
            <Button title="신고 보내기" loading={state.submitting} disabled={!state.type || Array.from(state.content).length > 500} onPress={() => { void flow.submit(); }} />
          </> : null}
          {state.reportId ? <View style={styles.success}><Text style={styles.label}>신고가 접수되었습니다.</Text><Text style={styles.caption}>신고 번호 {state.reportId} · 접수</Text>
            <Text style={styles.caption}>관리자 검수나 학습 반영이 완료됐다는 의미는 아닙니다.</Text></View> : null}
          <Message>{state.error}</Message>
          {!state.options && !state.loading && checkId ? <Button secondary title="신고 대상 다시 조회" onPress={() => { void flow.open(checkId); }} /> : null}
          {finished ? <TextLink label="내 신고 내역 확인" onPress={history} /> : null}
          <TextLink label="닫기" disabled={state.submitting} onPress={close} />
        </ScrollView>
      </SafeAreaView>
    </KeyboardAvoidingView>
  </Modal>;
}

const styles = StyleSheet.create({
  overlay: { flex: 1, justifyContent: 'flex-end', backgroundColor: '#17232F66' }, backdrop: { flex: 1, minHeight: 20 },
  sheet: { maxHeight: '94%', width: '100%', maxWidth: 600, alignSelf: 'center', backgroundColor: colors.background, borderTopLeftRadius: 22, borderTopRightRadius: 22, paddingTop: 18 },
  handle: { width: 40, height: 5, borderRadius: 3, backgroundColor: '#CFD7E0', alignSelf: 'center', marginBottom: 8 },
  titleRow: { flexDirection: 'row', alignItems: 'center', paddingLeft: 18, paddingRight: 8 }, title: { flex: 1, fontSize: 19, lineHeight: 29, fontWeight: '700', color: colors.text },
  close: { minWidth: 44, minHeight: 44, justifyContent: 'center', alignItems: 'center' }, closeText: { fontSize: 26, color: colors.secondary },
  body: { padding: 18, paddingTop: 4, gap: 12 }, caption: { fontSize: 12, lineHeight: 18, color: colors.secondary }, label: { color: colors.text, fontSize: 14, lineHeight: 21, fontWeight: '600' },
  target: { padding: 11, gap: 4, backgroundColor: colors.input, borderRadius: 14, minHeight: 48 },
  option: { padding: 11, minHeight: 48, borderWidth: 1, borderColor: colors.border, borderRadius: 14, flexDirection: 'row', alignItems: 'center', gap: 8 },
  selected: { borderColor: colors.primary, backgroundColor: colors.primarySoft }, disabled: { opacity: .45 },
  radio: { color: colors.muted, fontSize: 16 }, blue: { color: colors.primary }, optionText: { flex: 1, color: colors.text, fontSize: 13, lineHeight: 20 },
  input: { minHeight: 72, textAlignVertical: 'top' }, success: { backgroundColor: colors.primarySoft, borderRadius: 14, padding: space.md, gap: 8 },
});
