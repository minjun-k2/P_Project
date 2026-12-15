import { ActivityIndicator, Alert, Linking, Pressable, StyleSheet, Text, View } from 'react-native';

import { emergencyHeadline } from '@/api/emergency';
import type { EmergencyInfo } from '@/api/emergency';
import type { ChatTurn } from '@/features/consultation/conversation';
import { analyzedSentences, answerSegments, canHighlight, displayedAnswer, emergencyLabels, evidenceSummary, overallRisk, plainText, processingLabel, resultState, riskLabels, validDistribution } from '@/features/consultation/result';
import type { CheckView, SentenceAnalysis } from '@/features/consultation/result';
import type { RiskThresholds } from '@/api/check-result';
import { colors, fontSize, radius, space } from '@/theme/tokens';

export type DetailSelection = { kind: 'emergency'; view: CheckView } | { kind: 'evidence'; view: CheckView; sentenceId?: string };

export async function call119() {
  try { await Linking.openURL('tel:119'); }
  catch { Alert.alert('전화 연결 안내', '전화 앱을 열지 못했습니다. 직접 119로 전화해 주세요.'); }
}

export function ProbabilityBar({ label, value, color = colors.primary }: { label: string; value: number; color?: string }) {
  if (!Number.isFinite(value) || value < 0 || value > 1) return null;
  const percent = Math.round(value * 1000) / 10;
  return <View accessible accessibilityLabel={`${label} ${percent}%`} style={styles.probability}>
    <View style={styles.probabilityLabel}><Text style={styles.caption}>{label}</Text><Text style={[styles.percent, { color }]}>{percent}%</Text></View>
    <View style={styles.track}><View style={[styles.fill, { width: `${value * 100}%`, backgroundColor: color }]} /></View>
  </View>;
}

export function EmergencyBanner({ emergency, compact = false }: { emergency: EmergencyInfo | null; compact?: boolean }) {
  if (!emergency || emergency.level === 'GENERAL') return null;
  const immediate = emergency.level === 'IMMEDIATE_119';
  const headline = emergencyHeadline(emergency);
  return <View accessibilityRole="alert" accessibilityLiveRegion="assertive" style={[styles.emergency, compact && styles.compactEmergency]}>
    <Text style={[styles.emergencyTitle, compact && styles.compactTitle]}>{headline.title}</Text>
    {headline.detail ? <Text style={styles.emergencyDetail}>{headline.detail}</Text> : null}
    {compact && immediate ? <Text style={styles.caption}>위급하면 AI 답변·검사 결과를 기다리지 마세요.</Text> : null}
    {compact && emergency.guidance ? <Text style={styles.caption}>{emergency.guidance}</Text> : null}
    {!compact ? <>
      <Text style={styles.body}>위급하면 AI 답변이나 검사 결과를 기다리지 마세요.</Text>
      {emergency.guidance ? <Text style={styles.body}>{emergency.guidance}</Text> : null}
      <Text style={styles.caption}>{emergency.by === 'RULE' ? '응급 단어 규칙에 따른 안내입니다. 모델 확률을 뜻하지 않습니다.' : '서버에서 전달한 응급 안내입니다.'}</Text>
    </> : null}
    <Pressable accessibilityRole="button" accessibilityLabel="119에 전화하기" onPress={() => { void call119(); }} style={styles.callButton}>
      <Text style={styles.callText}>{compact ? '119 전화' : '119에 전화하기'}</Text>
    </Pressable>
  </View>;
}

function stateLabel(turn: ChatTurn) {
  if (turn.phase === 'sending') return '질문 전송 중';
  if (turn.phase === 'request-error') return '전송 확인 필요';
  if (turn.phase === 'paused') return '결과 조회 일시 정지';
  if (turn.phase === 'poll-error') return '결과 조회 중단 · 재조회 가능';
  if (!turn.result) return turn.checkId ? '검사 결과 미조회' : '검사 결과 없음';
  if (resultState(turn.result) === 'processing') return processingLabel(turn.result);
  const labels = { processing: '검사 진행 중', complete: '검사 완료', unavailable: '검사 불가', 'out-of-scope': '검사 범위 밖', 'generation-failed': 'AI 답변 생성 실패', unknown: '결과 확인 필요' };
  return labels[resultState(turn.result)];
}

export function ChatTurnView({ turn, busy, conversationEmergency, onRefresh, onDetail, onReport, external = false }: {
  turn: ChatTurn; busy: boolean; onRefresh: () => void; onDetail: (selection: DetailSelection) => void;
  conversationEmergency: EmergencyInfo | null;
  external?: boolean;
  onReport?: (checkId: string) => void;
}) {
  const result = turn.result;
  const answer = displayedAnswer(result, turn.storedAnswer);
  const state = result ? resultState(result) : null;
  const generating = state === 'processing' && result && processingLabel(result) === 'AI 답변 생성 중';
  const analyses = result ? analyzedSentences(result) : [];
  const highlight = !!answer && !!result && canHighlight(result, answer);
  const label = stateLabel(turn);
  const question = external ? result?.question : turn.question;
  return <View style={styles.turn}>
    {question ? <View style={styles.userRow}><View style={styles.userBubble}><Text selectable style={styles.userText}>{question}</Text></View></View> : null}
    <View style={styles.speaker}><View style={styles.aiIcon}><Text style={styles.aiText}>AI</Text></View>
      <Text style={styles.speakerText}>{external ? '외부 AI 답변 검사' : answer ? 'GuardRail AI' : 'GuardRail'}</Text><Text style={styles.caption}>{label}</Text>
    </View>
    {/* The persistent screen banner owns emergency guidance and the call button. */}
    {!conversationEmergency || conversationEmergency.level === 'GENERAL' ? <EmergencyBanner emergency={result?.emergency ?? null} /> : null}
    <View style={styles.assistantBubble}>
      {result?.combinedFlag === true ? <View accessibilityRole="alert" style={styles.flaggedSentence}>
        <Text style={styles.warningText}>응급 가능성이 감지됐지만 답변에 병원·119 권유가 없습니다. 상단 응급 안내를 먼저 확인하세요.</Text>
      </View> : null}
      {answer ? <>
        {external ? <Text style={styles.caption}>붙여넣은 외부 AI 답변 · GuardRail이 생성한 답변이 아닙니다.</Text> : null}
        {state !== 'complete' && state !== 'out-of-scope' ? <Text style={styles.warningText}>검사가 확인되지 않은 AI 답변입니다. 안전하다는 뜻이 아닙니다.</Text> : null}
        <Text selectable style={styles.body}>{answerSegments(answer, highlight ? analyses : []).map((segment, index) =>
          <Text key={index} style={segment.flagged ? styles.highlight : undefined}
            accessibilityRole={segment.flagged ? 'button' : undefined}
            onPress={segment.flagged ? () => onDetail({ kind: 'evidence', view: result!, sentenceId: segment.sentenceId }) : undefined}>{plainText(segment.text)}</Text>)}</Text>
        {analyses.length && !highlight ? <Text style={styles.caption}>검사 문장과 표시 답변의 UTF-16 위치 일치를 확인할 수 없어 본문 강조를 생략했습니다.</Text> : null}
      </> : <>
        <Text style={styles.bubbleTitle}>{turn.phase === 'sending' ? external ? '검사를 요청하고 있어요' : '질문을 보내고 있어요' : generating ? '건강 상담 답변을 만들고 있어요' : state === 'processing' ? '검사 중이에요' : external ? '검사된 답변을 아직 확인하지 못했어요.' : '아직 AI 답변을 제공받지 못했어요.'}</Text>
        <Text style={styles.body}>{turn.phase === 'sending' ? external ? '서버가 붙여넣기 검사를 접수하는 중입니다.' : '서버가 질문을 접수하는 중입니다.'
          : generating ? result.message : state === 'processing' ? '검사 결과를 확인하고 있어요. 검사가 끝나기 전에는 안전하다고 표시하지 않아요.'
          : result?.message || '답변이나 검사 결과를 확인할 수 없습니다.'}</Text>
      </>}
      {turn.systemMessages?.map((message, index) => <Text key={index} selectable style={styles.caption}>시스템 안내: {message}</Text>)}
      {turn.phase === 'sending' || state === 'processing' && turn.phase === 'checking' ? <ActivityIndicator color={colors.primary} /> : null}
      {result?.truncated ? <Text style={styles.warningText}>답변의 일부만 검사되었습니다. 전체 답변에 대한 결과가 아닙니다.</Text> : null}
      {result && answer && result.message ? <Text style={styles.caption}>{result.message}</Text> : null}
      {result?.scope === 'OUT' ? <View style={styles.scopeNotice}>
        <Text style={styles.bubbleTitle}>이 주제는 아직 검사 범위 밖이에요.</Text><Text style={styles.caption}>심뇌혈관 7개 질환을 중심으로 검사합니다. 답변이 안전하다는 의미는 아닙니다.</Text>
      </View> : null}
      {result?.generationFailed ? <Text accessibilityRole="alert" style={styles.warningText}>AI 답변 생성에 실패했습니다. 이미 제공된 응급 안내는 계속 유효합니다.</Text> : null}
      {analyses.length ? <View style={styles.metrics}><Text style={styles.caption}>문장별 위험 가능성</Text>
        {analyses.map((sentence, index) => {
          const risk = overallRisk(sentence.probabilities);
          return <Pressable key={sentence.id} accessibilityRole="button" accessibilityLabel={`${index + 1}번째 문장 근거 상세`}
            onPress={() => onDetail({ kind: 'evidence', view: result!, sentenceId: sentence.id })} style={sentence.flagged ? styles.flaggedSentence : styles.sentence}>
            {sentence.flagged ? <Text style={styles.warningText}>위험 표현 · 권장 안내가 아닙니다.</Text> : null}
            <Text style={styles.body}>{sentence.text ? plainText(sentence.text) : '검사 문장 원문 미제공'}</Text>
            {sentence.top ? <Text style={styles.caption}>대표 유형: {riskLabels[sentence.top]}</Text> : null}
            {risk === null ? <Text style={styles.caption}>문장별 위험 확률 미제공</Text> : <ProbabilityBar label={`${index + 1}번째 문장`} value={risk} color={sentence.flagged ? colors.danger : colors.primary} />}
            <Text style={styles.link}>위험 유형 · 적용 기준값 · 근거 상세</Text>
          </Pressable>;
        })}</View> : null}
      {result && validDistribution(result.m1, Object.keys(emergencyLabels)) ? <View style={styles.metrics}>
        <ProbabilityBar label="즉시 119 필요 가능성" value={result.m1.IMMEDIATE_119} />
        <Pressable accessibilityRole="button" onPress={() => onDetail({ kind: 'emergency', view: result })} style={styles.linkTouch}><Text style={styles.link}>응급 확률 상세 보기</Text></Pressable>
      </View> : null}
      {turn.error ? <Text accessibilityRole="alert" style={styles.warningText}>{turn.error}</Text> : null}
      {turn.phase === 'paused' ? <Text style={styles.caption}>결과 조회가 일시 중단되었어요. 검사 상태를 다시 조회할 수 있습니다.</Text> : null}
      {!answer && turn.phase !== 'sending' && state !== 'processing' ? <Text style={styles.warningText}>검사되지 않은 결과를 안전하다고 판단할 수 없어요.</Text> : null}
    </View>
    {turn.checkId && !['sending', 'checking'].includes(turn.phase) ? <Pressable accessibilityRole="button" disabled={busy}
      onPress={onRefresh} style={styles.retry}><Text style={styles.link}>검사 상태 다시 조회</Text></Pressable> : null}
    {result ? <View style={styles.actions}>
      <Pressable accessibilityRole="button" onPress={() => onDetail({ kind: 'emergency', view: result })} style={styles.detailButton}><Text style={styles.link}>{result.m1 ? '응급 확률 상세' : '응급 확률 미제공 · 안내'}</Text></Pressable>
      <Pressable accessibilityRole="button" onPress={() => onDetail({ kind: 'evidence', view: result })} style={styles.detailButton}><Text style={styles.link}>{analyses.length ? '근거 보기' : '근거 미제공 · 안내'}</Text></Pressable>
    </View> : null}
    {turn.checkId && onReport ? <Pressable accessibilityRole="button" onPress={() => onReport(turn.checkId!)} style={styles.linkTouch}>
      <Text style={styles.link}>검사 결과 신고</Text>
    </Pressable> : null}
  </View>;
}

export function EmergencyDetail({ view }: { view: CheckView }) {
  const probabilities = view.m1;
  return <View style={styles.details}>
    <Text accessibilityRole="header" style={styles.detailHeading}>응급 상황 분류 확률</Text>
    <Text style={styles.body}>M1 모델이 질문의 응급 가능성을 분류한 결과를 표시하는 영역입니다.</Text>
    {validDistribution(probabilities, Object.keys(emergencyLabels)) ? <View style={[styles.detailCard, styles.modelCard]}>
      {Object.entries(emergencyLabels).map(([key, label]) => <ProbabilityBar key={key} label={label}
        value={probabilities[key as keyof typeof emergencyLabels]} color={key === 'IMMEDIATE_119' ? colors.danger : key === 'URGENT_CARE' ? colors.warning : colors.primary} />)}
    </View> : <View style={styles.detailCard}><Text style={styles.body}>현재 백엔드 응답에는 M1 분류 확률이 없습니다. 임의의 확률을 표시하지 않습니다.</Text></View>}
    <Text style={styles.body}>모델의 즉시 119 안내: {view.m1Alert === null ? '미제공' : view.m1Alert ? '필요' : '기준 미해당'}</Text>
    <Text style={styles.caption}>M1 적용 기준값: {view.m1Threshold === null ? '미제공' : `${view.m1Threshold} (${Math.round(view.m1Threshold * 10000) / 100}%)`}</Text>
    {view.modelLevel ? <Text style={styles.caption}>최대 확률 분류: {emergencyLabels[view.modelLevel]} · 119 안내 여부와는 별개입니다.</Text> : null}
    <Text style={styles.caption}>{view.emergency?.by === 'RULE' ? '서버 응급 단어 규칙 안내는 모델 확률과 별개입니다.' : '119 안내는 서버 안내와 모델 alert 결과를 따릅니다.'}</Text>
    <View style={styles.scopeNotice}><Text style={styles.bubbleTitle}>확률이 낮아도 응급 상황을 배제할 수 없어요.</Text>
      <Text style={styles.body}>응급 단어 규칙 또는 서버의 응급 안내가 있으면 확률과 관계없이 안내를 먼저 확인하세요. 위급하면 결과를 기다리지 말고 119에 연락하세요.</Text></View>
    <Text style={styles.caption}>모델 확률은 의료진의 진단이나 처방이 아닙니다. 앱에서 임계값을 정하거나 안전 여부를 판정하지 않습니다.</Text>
  </View>;
}

function SentenceEvidence({ sentence, thresholds }: { sentence: SentenceAnalysis; thresholds: RiskThresholds | null }) {
  const total = overallRisk(sentence.probabilities);
  const probabilities = validDistribution(sentence.probabilities, Object.keys(riskLabels)) ? sentence.probabilities : null;
  const verdict = { SUPPORT: '관련 근거 · 일치 가능성', CONTRADICT: '관련 근거 · 불일치 가능성', NOT_FOUND: '관련 근거 · 근거 없음 분류' };
  return <View style={styles.details}>
    <View style={styles.detailCard}><Text style={styles.caption}>선택한 답변 문장</Text><Text selectable style={styles.body}>{sentence.text ? plainText(sentence.text) : '검사 문장 원문 미제공'}</Text>
      {total !== null ? <Text style={styles.warningText}>위험 가능성 {Math.round(total * 1000) / 10}%</Text> : <Text style={styles.caption}>위험 확률 미제공</Text>}
    </View>
    <Text style={styles.bubbleTitle}>위험 유형별 분류 확률</Text>
    <Text style={styles.caption}>서버의 문장 강조 판정: {sentence.flagged ? '강조 대상' : '강조 대상 아님'}{sentence.top ? ` · 대표 유형: ${riskLabels[sentence.top]}` : ''}</Text>
    <Text style={styles.caption}>병원·119 권유 표현: {sentence.careAdvice === null ? '미제공' : sentence.careAdvice ? '감지됨' : '감지되지 않음'}</Text>
    {Object.entries(riskLabels).map(([key, label]) =>
      <View key={key} style={styles.probability}>
        {probabilities ? <ProbabilityBar label={label} value={probabilities[key as keyof typeof riskLabels]}
          color={sentence.flagged && key !== 'SAFE' && key === sentence.top ? colors.danger : colors.primary} />
          : <Text style={styles.caption}>{label}: 확률 미제공</Text>}
        {key !== 'SAFE' ? <Text style={styles.caption}>적용 기준값: {thresholds ? `${thresholds[key as keyof RiskThresholds]} (${Math.round(thresholds[key as keyof RiskThresholds] * 10000) / 100}%)` : '미제공'}</Text> : null}
      </View>)}
    <View style={styles.detailCard}><Text style={styles.bubbleTitle}>{sentence.evidenceVerdict ? verdict[sentence.evidenceVerdict] : '관련 의료 근거 · 일치 판정 미제공'}</Text>
      <Text style={styles.caption}>{evidenceSummary(sentence)}</Text>
      {sentence.evidenceProbabilities ? Object.entries(verdict).map(([key, label]) => <ProbabilityBar key={key} label={label}
        value={sentence.evidenceProbabilities![key as keyof typeof verdict]} />) : <Text style={styles.caption}>근거 일치 판정 확률 미제공</Text>}
      {sentence.evidence.length ? sentence.evidence.map(item => <View key={item.id} style={styles.evidenceText}>
        <Text style={styles.caption}>근거 {item.id}</Text>
        {item.textVisible && item.text ? <Text selectable style={styles.body}>{item.text}</Text> : <Text style={styles.caption}>서버에서 표시를 허용한 근거 원문이 없습니다.</Text>}
        {item.source ? <Text style={styles.caption}>출처: {item.source}</Text> : null}
        {item.score !== null ? <Text style={styles.caption}>BM25 검색 점수: {item.score} (확률 아님)</Text> : null}
      </View>) : null}
    </View>
  </View>;
}

export function EvidenceDetail({ view, sentenceId }: { view: CheckView; sentenceId?: string }) {
  const sentences = analyzedSentences(view).filter(sentence => !sentenceId || sentence.id === sentenceId);
  return <View style={styles.details}>
    {view.scope === 'OUT' ? <Text style={styles.body}>검사 범위 밖에서는 M2 확률과 근거를 제공하지 않습니다. 답변이 안전하다는 뜻은 아닙니다.</Text>
      : sentences.length ? sentences.map(sentence => <SentenceEvidence key={sentence.id} sentence={sentence} thresholds={view.thresholds} />)
        : <View style={styles.detailCard}><Text style={styles.body}>문장별 검사 결과가 아직 제공되지 않았습니다. 근거 없음 판정과는 다릅니다.</Text></View>}
    <Text style={styles.caption}>문장별 전체 위험 가능성은 1 − SAFE 확률입니다. 강조 여부는 서버 판정을 그대로 사용하며 BM25 검색 점수는 확률로 표시하지 않습니다.</Text>
  </View>;
}

const styles = StyleSheet.create({
  turn: { gap: space.md, marginBottom: space.xl },
  userRow: { alignItems: 'flex-end' },
  userBubble: { maxWidth: '85%', backgroundColor: colors.primary, borderRadius: 16, paddingHorizontal: 14, paddingVertical: space.md },
  userText: { color: colors.background, fontSize: fontSize.body, lineHeight: 21 },
  speaker: { flexDirection: 'row', gap: space.sm, alignItems: 'center' },
  aiIcon: { borderRadius: 10, backgroundColor: colors.primarySoft, paddingHorizontal: 10, paddingVertical: 6 },
  aiText: { color: colors.primary, fontSize: fontSize.label, fontWeight: '700' },
  speakerText: { color: colors.secondary, fontSize: fontSize.label, fontWeight: '700' },
  assistantBubble: { marginLeft: 38, borderRadius: 16, padding: 13, gap: 9, backgroundColor: colors.input },
  body: { color: colors.text, fontSize: fontSize.body, lineHeight: 22 },
  bubbleTitle: { color: colors.text, fontSize: fontSize.button, fontWeight: '700', lineHeight: 24 },
  caption: { color: colors.secondary, fontSize: fontSize.label, lineHeight: 19 },
  warningText: { color: colors.danger, fontSize: fontSize.label, lineHeight: 20 },
  highlight: { color: colors.danger, backgroundColor: colors.dangerSoft, textDecorationLine: 'underline' },
  flaggedSentence: { backgroundColor: colors.dangerSoft, padding: 10, borderRadius: 10, gap: space.sm },
  sentence: { gap: space.sm },
  metrics: { borderTopWidth: 1, borderTopColor: colors.border, paddingTop: space.md, gap: space.md },
  probability: { gap: space.xs },
  probabilityLabel: { flexDirection: 'row', justifyContent: 'space-between', gap: space.sm },
  percent: { fontSize: 13, fontWeight: '700' },
  track: { height: 6, backgroundColor: colors.border, borderRadius: 6, overflow: 'hidden' },
  fill: { height: '100%', borderRadius: 6 },
  emergency: { backgroundColor: colors.dangerSoft, padding: 14, borderRadius: 16, gap: space.md },
  compactEmergency: { borderRadius: 0, paddingHorizontal: space.lg, paddingVertical: space.sm, gap: space.sm },
  emergencyTitle: { color: colors.danger, fontSize: fontSize.heading, fontWeight: '800', lineHeight: 28 },
  emergencyDetail: { color: colors.danger, fontSize: fontSize.body, fontWeight: '700', marginTop: 2 },
  compactTitle: { fontSize: fontSize.body, lineHeight: 22 },
  callButton: { backgroundColor: '#B92D27', borderRadius: radius.button, minHeight: 44, alignItems: 'center', justifyContent: 'center', paddingHorizontal: space.lg },
  callText: { color: colors.background, fontSize: fontSize.body, fontWeight: '700' },
  scopeNotice: { backgroundColor: colors.primarySoft, padding: 14, gap: space.sm, borderRadius: 14 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  detailButton: { minHeight: 44, borderWidth: 1, borderColor: colors.border, borderRadius: 22, justifyContent: 'center', paddingHorizontal: 12 },
  link: { color: colors.primary, fontSize: fontSize.label, lineHeight: 20 },
  linkTouch: { minHeight: 44, justifyContent: 'center' },
  retry: { minHeight: 44, alignSelf: 'flex-start', justifyContent: 'center' },
  details: { gap: space.lg },
  detailHeading: { color: colors.text, fontSize: 22, fontWeight: '700', lineHeight: 33 },
  detailCard: { padding: 14, gap: space.md, borderWidth: 1, borderColor: colors.border, borderRadius: 16 },
  modelCard: { backgroundColor: colors.input, borderWidth: 0, borderRadius: 14 },
  evidenceText: { backgroundColor: colors.input, padding: 12, borderRadius: 14, gap: space.sm },
});
