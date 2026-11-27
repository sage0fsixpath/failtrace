"use client";

import { Activity } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { useAuth } from "@/lib/auth-store";

import { Button } from "./ui";
import { useHydrated } from "./use-hydrated";

export function SiteHeader() {
  const hydrated = useHydrated();
  const token = useAuth((s) => s.token);
  const clear = useAuth((s) => s.clear);
  const router = useRouter();
  const signedIn = hydrated && token !== null;

  return (
    <header className="sticky top-0 z-10 border-b border-border bg-bg/90 backdrop-blur">
      <div className="mx-auto flex h-12 max-w-[1600px] items-center gap-6 px-4">
        <Link href="/" className="flex items-center gap-2 font-semibold tracking-tight">
          <Activity className="h-4 w-4 text-accent" aria-hidden />
          FailTrace
        </Link>
        <nav className="flex items-center gap-4 text-sm text-muted">
          {signedIn && (
            <>
              <Link href="/dashboard" className="hover:text-fg">
                Dashboard
              </Link>
              <Link href="/settings" className="hover:text-fg">
                Settings
              </Link>
            </>
          )}
          <Link href="/benchmarks" className="hover:text-fg">
            Benchmarks
          </Link>
          <Link href="/docs" className="hover:text-fg">
            Docs
          </Link>
        </nav>
        <div className="ml-auto flex items-center gap-2">
          {signedIn ? (
            <>
              <Link href="/investigations/new">
                <Button>New investigation</Button>
              </Link>
              <Button
                variant="ghost"
                onClick={() => {
                  clear();
                  router.push("/");
                }}
              >
                Sign out
              </Button>
            </>
          ) : (
            hydrated && (
              <Link href="/login">
                <Button variant="secondary">Sign in</Button>
              </Link>
            )
          )}
        </div>
      </div>
    </header>
  );
}
