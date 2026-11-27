"use client";

import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

interface AuthState {
  token: string | null;
  expiresAt: number | null;
  setToken: (token: string, expiresInSeconds: number) => void;
  clear: () => void;
}

// sessionStorage (not localStorage) limits token lifetime to the tab. Moving to httpOnly
// cookies / Supabase Auth is tracked in PROJECT_STATUS.md.
export const useAuth = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      expiresAt: null,
      setToken: (token, expiresInSeconds) =>
        set({ token, expiresAt: Date.now() + expiresInSeconds * 1000 }),
      clear: () => set({ token: null, expiresAt: null }),
    }),
    { name: "failtrace-auth", storage: createJSONStorage(() => sessionStorage) },
  ),
);

export function currentToken(): string | null {
  const { token, expiresAt, clear } = useAuth.getState();
  if (token && expiresAt && expiresAt > Date.now()) return token;
  if (token) clear();
  return null;
}
