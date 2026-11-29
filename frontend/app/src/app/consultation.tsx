import { useRef, useState } from 'react';
import { Alert, StyleSheet, Text, View } from 'react-native';

import { ApiError, errorMessage } from '@/api/client';
import { useAuth } from '@/auth/auth-context';
import { Screen } from '@/components/screen';
import { Button, Header } from '@/components/ui';
import { colors, fontSize, space } from '@/theme/tokens';

export default function ConsultationScreen() {
  const { session, user } = useAuth();
  const [pending, setPending] = useState(false);
  const submitting = useRef(false);
  async function logout() {
    if (submitting.current) return;
    submitting.current = true;
    setPending(true);
    try { await session.logout(); }
    catch (failure) {
      Alert.alert('로그아웃 안내', failure instanceof ApiError && failure.kind === 'storage'
        ? '메모리의 로그인 정보는 지웠지만 기기 보안 저장소 삭제를 확인하지 못했습니다. 기기 상태를 확인해 주세요.'
        : `${errorMessage(failure)} 기기의 로그인 정보는 삭제했습니다. 서버 로그아웃은 확인하지 못했습니다.`);
    }
    finally { submitting.current = false; setPending(false); }
  }
  return <Screen>
    <Header title="새 상담" />
    <View style={styles.content}>
      <Text accessibilityRole="header" style={styles.title}>{user?.nickname}님, 반가워요.</Text>
      <Text style={styles.body}>로그인에 성공했습니다.</Text>
      <Text style={styles.body}>건강 상담 화면은 다음 단계에서 연결합니다. 현재 AI 답변 생성과 모델 검사는 사용할 수 없습니다.</Text>
      <View style={styles.actions}><Button title="로그아웃" secondary loading={pending} onPress={() => { void logout(); }} /></View>
    </View>
  </Screen>;
}

const styles = StyleSheet.create({
  content: { paddingTop: space.xl, gap: space.lg },
  title: { fontSize: fontSize.heading, fontWeight: '700', color: colors.text, lineHeight: 30 },
  body: { fontSize: fontSize.body, lineHeight: 24, color: colors.secondary },
  actions: { marginTop: space.lg },
});
