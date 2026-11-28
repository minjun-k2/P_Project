import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { adminApi } from "./api/admin";
import { loadSession, saveSession, setOnExpired } from "./api/client";
import type { Session } from "./api/types";

interface AuthState {
  session: Session | null;
  login(loginId: string, password: string): Promise<void>;
  logout(): Promise<void>;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(() => loadSession());
  useEffect(() => setOnExpired(() => setSession(null)), []);

  async function login(loginId: string, password: string) {
    const s = await adminApi.login(loginId, password);
    if (s.role !== "ADMIN") {
      // 관리자 콘솔은 ADMIN 계정만. 일반 회원 토큰은 바로 버린다
      throw new Error("관리자 계정이 아닙니다");
    }
    saveSession(s);
    setSession(s);
  }

  async function logout() {
    await adminApi.logout();
    saveSession(null);
    setSession(null);
  }

  return <Ctx.Provider value={{ session, login, logout }}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("AuthProvider 밖에서 useAuth를 불렀습니다");
  return v;
}
