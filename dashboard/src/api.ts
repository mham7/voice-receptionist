import { useEffect, useState } from "react";

export interface Call {
  id: number;
  call_sid: string;
  channel: string;
  caller_phone: string;
  started_at: string;
  ended_at: string | null;
  outcome: string;
  transfer_reason: string;
}

export interface Turn {
  id: number;
  role: "caller" | "agent";
  text: string;
  confidence: number | null;
  llm_first_token_ms: number | null;
  first_audio_ms: number | null;
  total_ms: number | null;
  interrupted: boolean;
  created_at: string;
}

export interface ToolCall {
  id: number;
  name: string;
  arguments: string;
  result: string;
  ok: boolean;
  duration_ms: number;
  created_at: string;
}

export interface CallDetail {
  call: Call;
  turns: Turn[];
  tool_calls: ToolCall[];
}

export class Unauthorized extends Error {}

async function get<T>(path: string, token: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    headers: { Authorization: `Bearer ${token}` },
    signal,
  });
  if (response.status === 401) throw new Unauthorized("That token was not accepted.");
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.detail ?? `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

/** Fetch `path`, refreshing every `refreshMs`. Pass null to fetch nothing. */
export function useApi<T>(path: string | null, token: string, refreshMs = 5000) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: Error }>({
    path: null,
  });

  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    let timer: number | undefined;
    const load = async () => {
      try {
        const data = await get<T>(path, token, controller.signal);
        setState({ path, data });
      } catch (error) {
        if (controller.signal.aborted) return;
        setState({ path, error: error as Error });
        if (error instanceof Unauthorized) return;
      }
      timer = window.setTimeout(load, refreshMs);
    };
    void load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [path, token, refreshMs]);

  // Never show the previous call's data while the next one loads.
  return state.path === path ? state : { path };
}
