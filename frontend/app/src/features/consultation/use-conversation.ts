import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { AppState } from 'react-native';
import { useFocusEffect } from 'expo-router';

import { ConsultationApi } from '@/api/consultations';
import { useAuth } from '@/auth/auth-context';
import { Conversation } from '@/features/consultation/conversation';

export function useConversation() {
  const { session } = useAuth();
  const [conversation] = useState(() => new Conversation(new ConsultationApi({ request: session.request.bind(session) })));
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
  return { conversation, ...state };
}
