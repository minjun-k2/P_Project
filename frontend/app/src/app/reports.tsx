import { StyleSheet, Text, View } from 'react-native';
import { Screen } from '@/components/screen';
import { Header } from '@/components/ui';
import { colors, space } from '@/theme/tokens';

export default function ReportsScreen() {
  return <Screen><Header title="내 신고 내역" />
    <Text style={styles.description}>내가 접수한 신고의 처리 상태를 확인하는 화면입니다.</Text>
    <View style={styles.empty}>
      <Text style={styles.icon}>☷</Text>
      <Text accessibilityRole="header" style={styles.title}>아직 신고 내역을 조회할 수 없어요</Text>
      <Text style={styles.body}>신고 내역 조회 기능은 아직 제공되지 않습니다. 현재 이 화면에서는 신고 유무와 처리 상태를 확인할 수 없습니다.</Text>
    </View>
  </Screen>;
}
const styles = StyleSheet.create({
  description: { color: colors.secondary, fontSize: 13, lineHeight: 21, marginTop: space.sm },
  empty: { borderWidth: 1, borderColor: colors.border, borderRadius: 18, padding: space.xl, marginTop: space.xl, gap: space.md },
  icon: { fontSize: 28, color: colors.muted, textAlign: 'center' }, title: { fontSize: 16, fontWeight: '600', lineHeight: 25, color: colors.text, textAlign: 'center' }, body: { color: colors.secondary, fontSize: 14, lineHeight: 23 },
});
