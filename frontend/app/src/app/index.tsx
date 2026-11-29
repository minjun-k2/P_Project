import { ActivityIndicator, StyleSheet, Text, View } from 'react-native';
import { Redirect, router } from 'expo-router';

import { useAuth } from '@/auth/auth-context';
import { Screen } from '@/components/screen';
import { Button, Message, TextLink } from '@/components/ui';
import { colors, fontSize, radius, space } from '@/theme/tokens';

const features = [
  { title: '응급', description: '응급 상황 확인', color: colors.success, background: colors.successSoft },
  { title: '표현', description: '답변 속 위험 표현 검사', color: colors.warning, background: colors.warningSoft },
  { title: '근거', description: '관련 의료 근거 확인', color: colors.danger, background: colors.dangerSoft },
];

export default function StartScreen() {
  const { session, status, recoveryError } = useAuth();
  if (status === 'authenticated') return <Redirect href="/consultation" />;
  if (status === 'restoring') return <Screen><View style={styles.loading}><ActivityIndicator color={colors.primary} /><Text style={styles.loadingText}>로그인 상태 확인 중</Text></View></Screen>;
  return (
    <Screen>
      <View style={styles.intro}>
        <View accessible={false} style={styles.logo}><View style={styles.shield}><Text style={styles.shieldCheck}>✓</Text></View></View>
        <Text accessibilityRole="header" style={styles.title}>{'AI 건강 답변,\n믿기 전에 한 번 더.'}</Text>
        <Text style={styles.description}>질문하면 AI 답변과 함께 위험한 표현, 판단 근거, 응급 여부를 바로 알려 드려요.</Text>
        <View style={styles.cards}>{features.map(feature => <View key={feature.title} style={styles.card}>
          <View style={[styles.pill, { backgroundColor: feature.background }]}><Text style={[styles.pillText, { color: feature.color }]}>{feature.title}</Text></View>
          <Text style={styles.cardText}>{feature.description}</Text>
        </View>)}</View>
        <Text style={styles.notice}>진단·처방을 대신하지 않습니다. 현재 AI 답변 생성과 모델 검사는 준비 중입니다.</Text>
        {recoveryError ? <View><Message>{recoveryError}</Message><TextLink label="로그인 복구 다시 시도" onPress={() => { void session.restore(); }} /></View> : null}
      </View>
      <View style={styles.actions}>
        <Button title="시작하기" onPress={() => router.push('/signup')} />
        <Button title="이미 계정이 있어요 · 로그인" secondary onPress={() => router.push('/login')} />
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  intro: { paddingTop: 64 },
  logo: { width: 56, height: 56, borderRadius: radius.card, backgroundColor: colors.primarySoft, alignItems: 'center', justifyContent: 'center', marginBottom: space.xl },
  shield: { width: 20, height: 24, borderWidth: 2, borderColor: colors.primary, borderTopLeftRadius: 6, borderTopRightRadius: 6, borderBottomLeftRadius: 10, borderBottomRightRadius: 10, alignItems: 'center', justifyContent: 'center' },
  shieldCheck: { color: colors.primary, fontSize: 13, fontWeight: '700' },
  title: { fontSize: fontSize.hero, fontWeight: '800', lineHeight: 34, color: colors.text, letterSpacing: -0.7, marginBottom: space.md },
  description: { fontSize: fontSize.body, lineHeight: 24, color: colors.secondary },
  cards: { marginTop: 28, gap: 10 },
  card: { minHeight: 54, borderWidth: 1, borderColor: colors.border, borderRadius: radius.card, paddingHorizontal: 14, paddingVertical: space.md, flexDirection: 'row', alignItems: 'center', gap: space.md },
  pill: { borderRadius: 20, paddingHorizontal: 10, paddingVertical: space.xs },
  pillText: { fontSize: fontSize.label, fontWeight: '700' },
  cardText: { flex: 1, fontSize: fontSize.body, lineHeight: 20, color: colors.secondary },
  notice: { fontSize: fontSize.caption, lineHeight: 18, color: colors.secondary, marginTop: space.md },
  actions: { marginTop: 'auto', paddingTop: space.xxl, gap: 10 },
  loading: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: space.md },
  loadingText: { color: colors.secondary, fontSize: fontSize.body },
});
