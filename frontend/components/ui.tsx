import clsx from "clsx";
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from "react";

export function Button({
  variant = "primary",
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" | "ghost" }) {
  return (
    <button
      {...props}
      className={clsx(
        "inline-flex items-center justify-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        variant === "primary" && "bg-accent text-accent-fg hover:opacity-90",
        variant === "secondary" && "border border-border bg-surface hover:bg-surface-2",
        variant === "danger" && "border border-danger/40 text-danger hover:bg-danger/10",
        variant === "ghost" && "text-muted hover:bg-surface-2 hover:text-fg",
        className,
      )}
    />
  );
}

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...props}
      className={clsx(
        "w-full rounded-md border border-border bg-bg px-3 py-1.5 text-sm placeholder:text-muted focus:border-accent focus:outline-none",
        className,
      )}
    />
  );
}

export function Card({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={clsx("rounded-lg border border-border bg-surface", className)}>{children}</div>;
}

const SEVERITY_STYLE: Record<string, string> = {
  CRITICAL: "bg-danger/15 text-danger",
  ERROR: "bg-danger/10 text-danger",
  WARNING: "bg-warn/15 text-warn",
  INFO: "bg-surface-2 text-muted",
  DEBUG: "bg-surface-2 text-muted",
};

export function SeverityBadge({ severity }: { severity: string | null }) {
  return (
    <span
      className={clsx(
        "inline-block w-16 rounded px-1.5 py-0.5 text-center font-mono text-[11px] font-semibold",
        SEVERITY_STYLE[severity ?? ""] ?? "bg-surface-2 text-muted",
      )}
    >
      {severity ?? "—"}
    </span>
  );
}

export function ErrorText({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <p role="alert" className="text-sm text-danger">
      {message}
    </p>
  );
}

export function Notice({ children, tone = "info" }: { children: ReactNode; tone?: "info" | "warn" }) {
  return (
    <div
      className={clsx(
        "rounded-md border px-3 py-2 text-sm",
        tone === "warn" ? "border-warn/40 bg-warn/10 text-warn" : "border-border bg-surface-2 text-muted",
      )}
    >
      {children}
    </div>
  );
}
