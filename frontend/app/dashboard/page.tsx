"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { RequireAuth } from "@/components/require-auth";
import { Button, Card, ErrorText } from "@/components/ui";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/use-workspace";

function Dashboard() {
  const { workspace, error: wsError } = useWorkspace();
  const incidents = useQuery({
    queryKey: ["incidents", workspace?.id],
    queryFn: () => api.incidents(workspace!.id),
    enabled: Boolean(workspace),
  });

  return (
    <div className="mx-auto w-full max-w-5xl px-6 py-10">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Investigations</h1>
          <p className="mt-1 text-sm text-muted">{workspace?.name ?? "…"}</p>
        </div>
        <Link href="/investigations/new">
          <Button>New investigation</Button>
        </Link>
      </div>
      <ErrorText error={wsError ?? incidents.error} />

      <Card className="mt-6">
        {incidents.data && incidents.data.items.length === 0 ? (
          <p className="p-8 text-center text-sm text-muted">No incidents yet. Upload logs to start one.</p>
        ) : (
          <table className="w-full text-sm">
            <thead className="border-b border-border text-left text-xs uppercase tracking-wide text-muted">
              <tr>
                <th className="px-4 py-2 font-medium">Title</th>
                <th className="px-4 py-2 font-medium">Created</th>
                <th className="px-4 py-2 font-medium">Expires</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {incidents.data?.items.map((i) => (
                <tr key={i.id} className="hover:bg-surface-2">
                  <td className="px-4 py-2.5">
                    <Link href={`/investigations/${i.id}`} className="font-medium hover:text-accent">
                      {i.title}
                    </Link>
                  </td>
                  <td className="px-4 py-2.5 text-muted">{new Date(i.created_at).toLocaleString()}</td>
                  <td className="px-4 py-2.5 text-muted">
                    {i.expires_at ? new Date(i.expires_at).toLocaleDateString() : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {incidents.data && <p className="mt-3 text-xs text-muted">{incidents.data.total} incident(s)</p>}
    </div>
  );
}

export default function DashboardPage() {
  return (
    <RequireAuth>
      <Dashboard />
    </RequireAuth>
  );
}
