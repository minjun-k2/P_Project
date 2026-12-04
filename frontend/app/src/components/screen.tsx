import type { ComponentRef, PropsWithChildren, ReactNode, Ref } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { colors, space } from '@/theme/tokens';

export function Screen({ children, fixedHeader, scrollRef, onContentSizeChange }: PropsWithChildren<{
  fixedHeader?: ReactNode; scrollRef?: Ref<ComponentRef<typeof ScrollView>>; onContentSizeChange?: () => void;
}>) {
  return (
    <SafeAreaView style={styles.safeArea}>
      {fixedHeader ? <View style={styles.header}>{fixedHeader}</View> : null}
      <KeyboardAvoidingView style={styles.flex} behavior={Platform.OS === 'ios' ? 'padding' : 'height'}>
        <ScrollView ref={scrollRef} onContentSizeChange={onContentSizeChange} contentContainerStyle={styles.scrollContent} keyboardShouldPersistTaps="handled" keyboardDismissMode="on-drag">
          <View style={styles.content}>{children}</View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  header: { paddingHorizontal: space.xl },
  safeArea: { flex: 1, backgroundColor: colors.background },
  scrollContent: { flexGrow: 1, paddingHorizontal: space.xl, paddingBottom: space.lg },
  content: { flexGrow: 1, alignSelf: 'center', width: '100%', maxWidth: 480 },
});
