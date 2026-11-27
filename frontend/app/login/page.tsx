"use client";

import { useMutation } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { z } from "zod";

import { Button, Card, ErrorText, Input } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth-store";

const schema = z.object({
  email: z.email("Enter a valid email"),
  password: z.string().min(10, "Use at least 10 characters"),
});

export default function LoginPage() {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const setToken = useAuth((s) => s.setToken);
  const router = useRouter();

  const submit = useMutation({
    mutationFn: () => (mode === "login" ? api.login(email, password) : api.register(email, password)),
    onSuccess: (t) => {
      setToken(t.access_token, t.expires_in);
      router.push("/dashboard");
    },
  });

  return (
    <div className="mx-auto w-full max-w-sm px-6 py-20">
      <h1 className="text-2xl font-semibold tracking-tight">{mode === "login" ? "Sign in" : "Create an account"}</h1>
      <Card className="mt-6 p-5">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            // Password rules apply to new accounts only; existing accounts just need an email.
            const parsed = (mode === "register" ? schema : schema.pick({ email: true })).safeParse({ email, password });
            if (!parsed.success) {
              setFormError(parsed.error.issues[0]?.message ?? "Invalid input");
              return;
            }
            setFormError(null);
            submit.mutate();
          }}
        >
          <label className="block space-y-1 text-sm">
            <span>Email</span>
            <Input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          </label>
          <label className="block space-y-1 text-sm">
            <span>Password</span>
            <Input
              type="password"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          <ErrorText error={formError ?? submit.error} />
          <Button type="submit" className="w-full" disabled={submit.isPending}>
            {submit.isPending ? "Working…" : mode === "login" ? "Sign in" : "Create account"}
          </Button>
        </form>
      </Card>
      <button
        type="button"
        className="mt-4 text-sm text-muted hover:text-fg"
        onClick={() => {
          setMode(mode === "login" ? "register" : "login");
          setFormError(null);
          submit.reset();
        }}
      >
        {mode === "login" ? "No account? Create one" : "Have an account? Sign in"}
      </button>
    </div>
  );
}
