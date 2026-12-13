import { useEffect, useState, useSyncExternalStore } from 'react';
import { ActivityIndicator, Alert, KeyboardAvoidingView, Modal, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';

import { HistoryApi, titleError } from '@/api/history';
import type { SavedSession } from '@/api/history';
import { useAuth } from '@/auth/auth-context';
import { Button, Field, Message } from '@/components/ui';
import { HistoryStore, historySection, searchLoaded } from '@/features/history/history-store';
import { colors, fontSize, radius, space } from '@/theme/tokens';

export function HistoryPanel({ visible, selectedId, onClose, onNew, onSelect, onSettings, onLogout, loggingOut, onPaste, onReports }: {
  visible: boolean; selectedId: number | null; onClose: () => void; onNew: () => void;
  onSelect: (row: SavedSession) => void; onSettings: () => void; onLogout: () => void; loggingOut: boolean;
  onPaste: () => void;
  onReports?: () => void;
}) {
  const { session, user } = useAuth();
  const [store] = useState(() => new HistoryStore(new HistoryApi(session)));
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<SavedSession | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [title, setTitle] = useState('');
  const [invalid, setInvalid] = useState<string | null>(null);
  useEffect(() => {
    if (visible) store.open();
    else { store.close(); setQuery(''); setSelected(null); setTitle(''); setRenaming(false); setInvalid(null); }
    return () => store.close();
  }, [visible, store]);

  const rows = searchLoaded(state.rows, query);
  const groups = ['고정', '오늘', '어제', '지난 7일', '이전'].map(label => ({ label, rows: rows.filter(row => historySection(row) === label) }));
  function options(row: SavedSession) { setSelected(row); setRenaming(false); setInvalid(null); setTitle(''); }
  async function rename() {
    const error = titleError(title); setInvalid(error);
    if (!selected || error) return;
    if (await store.rename(selected.session_id, title)) { setSelected(null); setTitle(''); }
  }
  function remove(row: SavedSession) {
    Alert.alert('상담 삭제', '이 상담의 대화와 연결된 개인 기록을 삭제할까요? 삭제한 대화는 복구할 수 없습니다.', [
      { text: '취소', style: 'cancel' },
      { text: '삭제', style: 'destructive', onPress: () => { void store.remove(row.session_id).then(ok => { if (ok) setSelected(null); }); } },
    ]);
  }

  return <Modal visible={visible} transparent animationType="fade" onRequestClose={() => selected ? setSelected(null) : onClose()}>
    {/* Modal은 앱의 SafeAreaProvider 밖에 그려져 여백이 0으로 들어오므로 안에서 다시 잰다 (iPhone 상태 표시줄 겹침) */}
    <SafeAreaProvider><View style={styles.root}>
      <Pressable accessibilityRole="button" accessibilityLabel="상담 기록 닫기" style={StyleSheet.absoluteFill} onPress={onClose} />
      <SafeAreaView style={styles.panel} accessibilityViewIsModal accessibilityElementsHidden={selected !== null} importantForAccessibility={selected ? 'no-hide-descendants' : 'auto'}>
        <View style={styles.heading}>
          <Text accessibilityRole="header" style={styles.brand}>의료AI</Text>
          <Pressable accessibilityRole="button" accessibilityLabel="상담 기록 닫기" style={styles.iconButton} onPress={onClose}><Text style={styles.close}>×</Text></Pressable>
        </View>
        <View style={styles.top}>
          <Button title="＋ 새 상담" onPress={onNew} disabled={state.mutating || loggingOut} />
          <Button title="다른 AI 답변 검사" secondary onPress={onPaste} disabled={state.mutating || loggingOut} />
          {onReports ? <Button title="내 신고 내역" secondary onPress={onReports} disabled={state.mutating || loggingOut} /> : null}
          <View style={styles.search}>
            <Text style={styles.searchIcon}>⌕</Text>
            <TextInput accessibilityLabel="불러온 기록의 제목 검색" placeholder="불러온 기록의 제목 검색" placeholderTextColor={colors.muted}
              value={query} onChangeText={setQuery} autoCorrect={false} autoCapitalize="none" style={styles.searchInput} />
          </View>
          <Text style={styles.caption}>불러온 {state.rows.length}개 제목만 검색해요. 더 불러오면 검색 범위가 넓어져요.</Text>
          {!user?.save_history ? <Text style={styles.caption}>저장 동의가 꺼져 있어요. 이전에 저장한 기록은 삭제 전까지 유지됩니다.</Text> : null}
        </View>
        <ScrollView style={styles.flex} contentContainerStyle={styles.list} keyboardShouldPersistTaps="handled">
          {groups.map(group => group.rows.length ? <View key={group.label} style={styles.group}>
            <Text style={styles.groupLabel}>{group.label}</Text>
            {group.rows.map(row => <View key={row.session_id} style={[styles.record, row.session_id === selectedId && styles.current]}>
              <Pressable accessibilityRole="button" accessibilityLabel={`${row.title} 상담 열기`} onPress={() => onSelect(row)} disabled={state.mutating || loggingOut} style={styles.recordMain}>
                <Text numberOfLines={2} style={styles.recordTitle}>{row.title}</Text>
                <Text style={styles.caption}>{row.pinned ? '고정됨 · ' : ''}{new Date(row.updated_at).toLocaleDateString('ko-KR')}</Text>
              </Pressable>
              <Pressable accessibilityRole="button" accessibilityLabel={`${row.title} 기록 메뉴`} onPress={() => options(row)} disabled={state.mutating} style={styles.iconButton}><Text style={styles.more}>···</Text></Pressable>
            </View>)}
          </View> : null)}
          {state.loading ? <ActivityIndicator accessibilityLabel="상담 기록 불러오는 중" color={colors.primary} style={styles.loading} /> : null}
          {!state.loading && !state.error && !rows.length ? <Text style={styles.empty}>{query ? '불러온 기록에 일치하는 제목이 없어요.' : '저장된 상담 기록이 없어요.'}</Text> : null}
          <Message>{state.error}</Message>
          <View style={styles.controls}>
            {state.hasMore ? <Button title="기록 더 불러오기" secondary disabled={state.loading || state.mutating} onPress={() => { void store.loadMore(); }} /> : null}
            <Button title="새로고침" secondary disabled={state.loading || state.mutating} onPress={() => { void store.refresh(); }} />
          </View>
        </ScrollView>
        <View style={styles.footer}>
          <View style={styles.footerRow}><Text numberOfLines={1} style={styles.nickname}>{user?.nickname}님</Text>
            <Pressable accessibilityRole="button" onPress={onSettings} style={styles.settings}><Text style={styles.link}>⚙ 설정</Text></Pressable></View>
          <Pressable accessibilityRole="button" disabled={loggingOut || state.mutating} onPress={onLogout} style={styles.logout}><Text style={styles.caption}>{loggingOut ? '로그아웃 중…' : '로그아웃'}</Text></Pressable>
        </View>
      </SafeAreaView>
      {selected ? <KeyboardAvoidingView style={styles.sheetLayer} behavior={Platform.OS === 'ios' ? 'padding' : 'height'}>
        <Pressable accessibilityRole="button" accessibilityLabel="기록 메뉴 닫기" disabled={state.mutating} style={StyleSheet.absoluteFill} onPress={() => { setSelected(null); setTitle(''); }} />
        <SafeAreaView edges={['bottom']} style={styles.sheet} accessibilityViewIsModal>
          <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={styles.sheetContent}>
            <View style={styles.handle} />
            <Text style={styles.sheetTitle}>{selected.title}</Text>
            <Text style={styles.caption}>{new Date(selected.updated_at).toLocaleDateString('ko-KR')}</Text>
            {renaming ? <View style={styles.rename}>
              <Field label="상담 제목" value={title} onChangeText={value => { setTitle(value); setInvalid(null); }} maxLength={80} hint="1~40자 · 개인정보는 입력하지 마세요." error={invalid ?? undefined} editable={!state.mutating} autoFocus />
              <Button title="제목 저장" loading={state.mutating} onPress={() => { void rename(); }} />
            </View> : <>
              <MenuItem label="제목 변경" onPress={() => { setTitle(selected.title); setRenaming(true); }} disabled={state.mutating} />
              <MenuItem label={selected.pinned ? '상단 고정 해제' : '상단 고정'} disabled={state.mutating} onPress={() => { void store.pin(selected.session_id, !selected.pinned).then(ok => { if (ok) setSelected(null); }); }} />
              <MenuItem label="상담 삭제" danger disabled={state.mutating} onPress={() => remove(selected)} />
            </>}
            <Message>{state.error}</Message>
            <MenuItem label="닫기" disabled={state.mutating} onPress={() => { setSelected(null); setTitle(''); }} />
          </ScrollView>
        </SafeAreaView>
      </KeyboardAvoidingView> : null}
    </View></SafeAreaProvider>
  </Modal>;
}

function MenuItem({ label, onPress, danger, disabled }: { label: string; onPress: () => void; danger?: boolean; disabled?: boolean }) {
  return <Pressable accessibilityRole="button" disabled={disabled} onPress={onPress} style={styles.menuRow}><Text style={[styles.menuText, danger && styles.danger]}>{label}</Text></Pressable>;
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: '#00000055' }, flex: { flex: 1 },
  panel: { width: '84%', maxWidth: 360, flex: 1, backgroundColor: colors.background },
  heading: { flexDirection: 'row', alignItems: 'center', paddingLeft: space.xl, paddingRight: space.sm, minHeight: 56 },
  brand: { flex: 1, color: colors.text, fontSize: 20, fontWeight: '700' },
  iconButton: { width: 44, minHeight: 44, alignItems: 'center', justifyContent: 'center' }, close: { color: colors.secondary, fontSize: 28 }, more: { fontSize: 23, color: colors.secondary },
  top: { paddingHorizontal: space.lg, gap: space.sm },
  search: { flexDirection: 'row', alignItems: 'center', backgroundColor: colors.input, borderRadius: radius.input, marginTop: space.xs },
  searchIcon: { fontSize: 26, color: colors.muted, paddingLeft: space.md }, searchInput: { flex: 1, minWidth: 0, minHeight: 46, fontSize: 12, padding: space.sm, color: colors.text },
  caption: { fontSize: fontSize.caption, lineHeight: 18, color: colors.secondary }, list: { paddingHorizontal: space.md, paddingBottom: space.lg },
  group: { marginTop: space.lg }, groupLabel: { color: colors.muted, fontSize: 12, marginHorizontal: space.sm, marginBottom: space.xs },
  record: { flexDirection: 'row', alignItems: 'center', borderRadius: 12 }, current: { backgroundColor: colors.primarySoft },
  recordMain: { flex: 1, padding: space.sm, gap: space.xs, minHeight: 68, justifyContent: 'center' }, recordTitle: { fontSize: 14, lineHeight: 21, color: colors.text, fontWeight: '500' },
  loading: { padding: space.lg }, empty: { padding: space.lg, color: colors.secondary, fontSize: 13, lineHeight: 21 }, controls: { gap: space.sm, marginTop: space.md },
  footer: { borderTopWidth: 1, borderColor: colors.border, paddingHorizontal: space.lg, paddingTop: space.sm },
  footerRow: { flexDirection: 'row', alignItems: 'center' }, nickname: { flex: 1, fontSize: 14, fontWeight: '600', color: colors.text }, settings: { minHeight: 44, justifyContent: 'center', paddingLeft: space.md }, link: { color: colors.primary, fontSize: 13 }, logout: { minHeight: 44, justifyContent: 'center' },
  sheetLayer: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0, backgroundColor: '#00000044', justifyContent: 'flex-end' },
  sheet: { maxHeight: '85%', width: '100%', maxWidth: 600, alignSelf: 'center', backgroundColor: colors.background, borderTopLeftRadius: 24, borderTopRightRadius: 24 },
  sheetContent: { paddingHorizontal: space.xl, paddingBottom: space.md }, handle: { width: 40, height: 4, borderRadius: 2, backgroundColor: colors.border, alignSelf: 'center', marginTop: space.md, marginBottom: space.xl },
  sheetTitle: { color: colors.text, fontSize: 17, lineHeight: 26, fontWeight: '700' }, menuRow: { minHeight: 56, justifyContent: 'center', borderBottomWidth: StyleSheet.hairlineWidth, borderColor: colors.border }, menuText: { fontSize: 15, color: colors.text }, danger: { color: colors.danger }, rename: { marginTop: space.lg },
});
