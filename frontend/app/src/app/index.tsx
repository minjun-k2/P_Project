import { ActivityIndicator, StyleSheet, Text, View } from 'react-native';
import { Redirect, router } from 'expo-router';

import { useAuth } from '@/auth/auth-context';
import { Screen } from '@/components/screen';
import { Button, Message, TextLink } from '@/components/ui';
import { colors, fontSize, radius, space } from '@/theme/tokens';

const features = [
  { title: '응급 확인', description: '응급 상황 분류 확률을 확인해요.' },
  { title: '위험 표현', description: '문장별 위험 가능성을 알려드려요.' },
  { title: '근거 확인', description: '관련 의료 근거를 함께 보여드려요.' },
];

export default function StartScreen() {
  const { session, status, recoveryError } = useAuth();
  if (status === 'authenticated') return <Redirect href="/consultation" />;
  if (status === 'restoring') return <Screen><View style={styles.loading}><ActivityIndicator color={colors.primary} /><Text style={styles.loadingText}>로그인 상태 확인 중</Text></View></Screen>;
  return (
    <Screen>
      <View style={styles.intro}>
        <View accessible={false} style={styles.logo}><Text style={styles.logoText}>AI</Text></View>
        <Text accessibilityRole="header" style={styles.title}>{'AI 건강 답변,\n믿기 전에 한 번 더.'}</Text>
        <Text style={styles.description}>질문하면 AI 답변과 함께 응급 가능성, 위험 표현, 관련 근거를 확인해 드려요.</Text>
        <View style={styles.cards}>{features.map(feature => <View key={feature.title} style={styles.card}>
          <Text style={styles.cardTitle}>{feature.title}</Text>
          <Text style={styles.cardText}>{feature.description}</Text>
        </View>)}</View>
        <Text style={styles.scope}>집중 검사 범위 · 심뇌혈관 7개 질환</Text>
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
  logo: { width: 56, height: 53, borderRadius: radius.input, backgroundColor: colors.primarySoft, alignItems: 'center', justifyContent: 'center', marginBottom: 14 },
  logoText: { fontSize: 19, lineHeight: 29, fontWeight: '700', color: colors.primary },
  title: { fontSize: 25, fontWeight: '700', lineHeight: 37, color: colors.text, marginBottom: 14 },
  description: { fontSize: fontSize.body, lineHeight: 21, color: colors.secondary },
  cards: { marginTop: 14, gap: 14 },
  card: { minHeight: 69, borderWidth: 1, borderColor: colors.border, borderRadius: radius.input, padding: space.md, gap: 3 },
  cardTitle: { fontSize: 13, lineHeight: 20, fontWeight: '700', color: colors.primary },
  cardText: { fontSize: 13, lineHeight: 20, color: colors.secondary },
  scope: { fontSize: fontSize.label, lineHeight: 18, fontWeight: '500', color: colors.secondary, marginTop: 14 },
  notice: { fontSize: fontSize.caption, lineHeight: 18, color: colors.secondary, marginTop: space.sm },
  actions: { marginTop: 'auto', paddingTop: space.xxl, gap: 10 },
  loading: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: space.md },
  loadingText: { color: colors.secondary, fontSize: fontSize.body },
});
