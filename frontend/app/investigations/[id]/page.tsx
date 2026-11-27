import { Suspense } from "react";

import { RequireAuth } from "@/components/require-auth";

import { InvestigationWorkspace } from "./workspace";

// The incident id is only known at request time; useParams suspends under Cache Components,
// so the client workspace sits inside a Suspense boundary.
export default function InvestigationPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-muted">Loading…</div>}>
      <RequireAuth>
        <InvestigationWorkspace />
      </RequireAuth>
    </Suspense>
  );
}
