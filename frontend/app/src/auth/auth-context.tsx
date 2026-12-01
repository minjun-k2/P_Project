import { createContext, useContext, useEffect, useState, useSyncExternalStore } from 'react';
import type { PropsWithChildren } from 'react';

import { AuthApi } from '@/api/auth';
import { ApiClient } from '@/api/client';
import { secureTokenStore } from '@/auth/secure-token-store';
import { SessionManager } from '@/auth/session';

const AuthContext = createContext<SessionManager | null>(null);

export function AuthProvider({ children }: PropsWithChildren) {
  const [session] = useState(() => new SessionManager(
    new AuthApi(new ApiClient(process.env.EXPO_PUBLIC_API_BASE_URL)), secureTokenStore,
  ));
  useEffect(() => { void session.restore(); }, [session]);
  return <AuthContext.Provider value={session}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const session = useContext(AuthContext);
  if (!session) throw new Error('AuthProvider is required');
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot, session.getSnapshot);
  return { session, ...state };
}
