import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { AppState } from 'react-native';
import { useFocusEffect } from 'expo-router';

import { ConsultationApi } from '@/api/consultations';
import { HistoryApi } from '@/api/history';
import { useAuth } from '@/auth/auth-context';
import { Conversation } from '@/features/consultation/conversation';
import { onHistoryDeleted, onHistoryUpdated } from '@/features/history/events';

export function useConversation() {
  const { session } = useAuth();
  const [conversation] = useState(() => {
    const requester = { request: session.request.bind(session) };
    return new Conversation(new ConsultationApi(requester), undefined, new HistoryApi(requester));
  });
  const state = useSyncExternalStore(conversation.subscribe, conversation.getSnapshot, conversation.getSnapshot);
  useFocusEffect(useCallback(() => {
    if (AppState.currentState === 'active' || AppState.currentState === null) conversation.resume();
    const listener = AppState.addEventListener('change', next => {
      if (next === 'active') conversation.resume();
      else conversation.pause();
    });
    return () => { listener.remove(); conversation.pause(); };
  }, [conversation]));
  useEffect(() => () => conversation.dispose(), [conversation]);
  useEffect(() => onHistoryDeleted(id => conversation.forgetHistory(id)), [conversation]);
  useEffect(() => onHistoryUpdated(row => conversation.updateHistoryTitle(row.session_id, row.title)), [conversation]);
  return { conversation, ...state };
}
