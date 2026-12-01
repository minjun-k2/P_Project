import { useState } from 'react';
import type { ComponentRef, ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import type { TextInputProps } from 'react-native';
import { router } from 'expo-router';

import { colors, fontSize, radius, space } from '@/theme/tokens';

export function Button({ title, onPress, loading = false, disabled = false, secondary = false }: {
  title: string; onPress: () => void; loading?: boolean; disabled?: boolean; secondary?: boolean;
}) {
  return (
    <Pressable accessibilityRole="button" accessibilityState={{ disabled: disabled || loading, busy: loading }}
      disabled={disabled || loading} onPress={onPress}
      style={({ pressed }) => [styles.button, secondary && styles.secondaryButton, (pressed || disabled || loading) && styles.dim]}>
      {loading ? <ActivityIndicator color={secondary ? colors.primary : colors.background} />
        : <Text style={[styles.buttonText, secondary && styles.secondaryButtonText]}>{title}</Text>}
    </Pressable>
  );
}

export function Header({ title, onBack }: { title?: string; onBack?: () => void }) {
  return (
    <View style={styles.header}>
      <Pressable accessibilityRole="button" accessibilityLabel="뒤로 가기" hitSlop={8} style={styles.back}
        onPress={onBack ?? (() => router.canGoBack() ? router.back() : router.replace('/'))}>
        <Text style={styles.chevron}>‹</Text>
      </Pressable>
      {title ? <Text accessibilityRole="header" style={styles.headerTitle}>{title}</Text> : null}
      <View style={styles.headerSpacer} />
    </View>
  );
}

export function Message({ children, success = false }: { children?: ReactNode; success?: boolean }) {
  if (!children) return null;
  return <Text accessibilityRole="alert" accessibilityLiveRegion="polite" style={[styles.message, success && styles.success]}>{children}</Text>;
}

export function Field({ label, error, hint, right, inputRef, ...props }: TextInputProps & {
  label: string; error?: string; hint?: string; right?: ReactNode; inputRef?: React.Ref<ComponentRef<typeof TextInput>>;
}) {
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <View style={[styles.inputBox, !!error && styles.inputError, props.editable === false && styles.dim]}>
        <TextInput ref={inputRef} accessibilityLabel={label} placeholderTextColor={colors.muted}
          autoCapitalize="none" autoCorrect={false} spellCheck={false} {...props}
          style={[styles.input, props.style]} />
        {right}
      </View>
      {error ? <Message>{error}</Message> : hint ? <Text style={styles.hint}>{hint}</Text> : null}
    </View>
  );
}

export function PasswordField(props: Omit<Parameters<typeof Field>[0], 'secureTextEntry' | 'right'>) {
  const [visible, setVisible] = useState(false);
  return <Field {...props} secureTextEntry={!visible} right={
    <Pressable accessibilityRole="button" accessibilityLabel={`${props.label} ${visible ? '숨기기' : '표시'}`}
      disabled={props.editable === false} onPress={() => setVisible(value => !value)} style={styles.inlineAction}>
      <Text style={styles.inlineText}>{visible ? '숨기기' : '보기'}</Text>
    </Pressable>
  } />;
}

export function Checkbox({ checked, onChange, label, badge, detail, onDetail, disabled = false, strong = false }: {
  checked: boolean; onChange: () => void; label: string; badge?: string;
  detail?: string; onDetail?: () => void; disabled?: boolean; strong?: boolean;
}) {
  return (
    <View style={styles.checkRow}>
      <Pressable accessibilityRole="checkbox" accessibilityLabel={label} accessibilityState={{ checked, disabled }}
        onPress={onChange} disabled={disabled} style={styles.checkTouch}>
        <View style={[styles.check, checked && styles.checked]}>{checked ? <Text style={styles.tick}>✓</Text> : null}</View>
        {badge ? <Text style={[styles.badge, badge === '선택' && styles.optionalBadge]}>{badge}</Text> : null}
        <Text style={[styles.checkLabel, strong && styles.strong]}>{label}</Text>
      </Pressable>
      {onDetail ? <Pressable accessibilityRole="button" accessibilityLabel={`${label} 상세 보기`} hitSlop={4}
        onPress={onDetail} style={styles.detailButton}><Text style={styles.detailText}>{detail ?? '보기'}</Text></Pressable> : null}
    </View>
  );
}

export function TextLink({ label, onPress, disabled = false }: { label: string; onPress: () => void; disabled?: boolean }) {
  return <Pressable accessibilityRole="link" onPress={onPress} disabled={disabled} style={styles.textLink}>
    <Text style={styles.linkText}>{label}</Text>
  </Pressable>;
}

const styles = StyleSheet.create({
  button: { minHeight: 52, borderRadius: radius.button, backgroundColor: colors.primary, justifyContent: 'center', alignItems: 'center', padding: space.md },
  secondaryButton: { backgroundColor: colors.input },
  buttonText: { color: colors.background, fontSize: fontSize.button, fontWeight: '700', textAlign: 'center' },
  secondaryButtonText: { color: colors.text },
  dim: { opacity: 0.6 },
  header: { minHeight: 56, flexDirection: 'row', alignItems: 'center', marginBottom: space.xs },
  back: { minWidth: 44, minHeight: 44, justifyContent: 'center', marginLeft: -space.sm },
  chevron: { fontSize: 34, lineHeight: 38, color: colors.text, paddingLeft: space.sm },
  headerTitle: { flex: 1, textAlign: 'center', fontWeight: '700', fontSize: fontSize.button, color: colors.text },
  headerSpacer: { width: 36 },
  field: { marginBottom: space.lg },
  label: { fontSize: fontSize.label, fontWeight: '600', color: colors.text, marginBottom: space.sm },
  inputBox: { flexDirection: 'row', alignItems: 'center', backgroundColor: colors.input, borderRadius: radius.input, borderWidth: 1, borderColor: 'transparent', minHeight: 50 },
  inputError: { borderColor: colors.danger, backgroundColor: colors.background },
  input: { flex: 1, minWidth: 0, minHeight: 48, paddingHorizontal: 14, paddingVertical: space.md, fontSize: fontSize.body, color: colors.text, textAlignVertical: 'center' },
  inlineAction: { minHeight: 44, justifyContent: 'center', paddingHorizontal: space.md },
  inlineText: { fontSize: fontSize.label, color: colors.secondary },
  hint: { fontSize: fontSize.caption, lineHeight: 17, color: colors.secondary, marginTop: space.xs },
  message: { fontSize: fontSize.label, lineHeight: 19, color: colors.danger, marginTop: space.xs },
  success: { color: colors.success },
  checkRow: { flexDirection: 'row', alignItems: 'center', minHeight: 36 },
  checkTouch: { flex: 1, flexDirection: 'row', alignItems: 'center', minHeight: 44, gap: 10 },
  check: { width: 20, height: 20, borderRadius: 6, borderWidth: 1.5, borderColor: '#B9C5D5', backgroundColor: colors.background, justifyContent: 'center', alignItems: 'center' },
  checked: { borderColor: colors.primary, backgroundColor: colors.primary },
  tick: { fontSize: 14, fontWeight: '700', color: colors.background, lineHeight: 18 },
  checkLabel: { flex: 1, fontSize: fontSize.body, lineHeight: 20, color: colors.text },
  strong: { fontWeight: '700' },
  badge: { fontSize: 10, fontWeight: '600', color: colors.primary, marginRight: -2 },
  optionalBadge: { color: colors.muted },
  detailButton: { minWidth: 40, minHeight: 44, justifyContent: 'center', alignItems: 'flex-end' },
  detailText: { fontSize: fontSize.label, color: colors.muted },
  textLink: { minHeight: 44, paddingHorizontal: space.xs, justifyContent: 'center' },
  linkText: { fontSize: fontSize.body, color: colors.primary, fontWeight: '700' },
});
