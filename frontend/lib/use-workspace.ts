"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "./api";

/** The user's first workspace. Multi-workspace switching comes with workspace settings. */
export function useWorkspace() {
  const query = useQuery({ queryKey: ["workspaces"], queryFn: api.workspaces });
  return { ...query, workspace: query.data?.[0] };
}
