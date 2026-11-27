"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { currentToken, useAuth } from "@/lib/auth-store";

import { useHydrated } from "./use-hydrated";

export function RequireAuth({ children }: { children: React.ReactNode }) {
  const hydrated = useHydrated();
  const token = useAuth((s) => s.token);
  const router = useRouter();
  const valid = hydrated && token !== null && currentToken() !== null;

  useEffect(() => {
    if (hydrated && !valid) router.replace("/login");
  }, [hydrated, valid, router]);

  if (!valid) return <div className="p-8 text-sm text-muted">Loading…</div>;
  return <>{children}</>;
}
