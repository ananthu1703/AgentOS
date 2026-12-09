"use client";

// Live run events (Server-Sent Events from GET /runs/{id}/events).
//
// The browser's EventSource can't send our Authorization header, so the stream is
// read with fetch. Events are signals: on `step`/`status` the page reloads the run
// (onChange), so a dropped connection never leaves it wrong, only less live.

import { useEffect, useRef, useState } from "react";

import { authHeaders } from "./api";
import { useSession } from "./session";

export interface LiveState {
  connected: boolean;
  /** The agent the model is working for right now, if any. */
  thinking: string | null;
  /** Text an agent is writing at this moment (cleared once its turn is saved). */
  writing: { agent: string; text: string } | null;
}

const FINISHED = new Set(["completed", "failed"]);

export function useRunEvents(runId: string, onChange: () => void): LiveState {
  const { token, organization } = useSession();
  const [state, setState] = useState<LiveState>({ connected: false, thinking: null, writing: null });
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  });

  useEffect(() => {
    if (!token || !organization) return;
    const controller = new AbortController();
    let finished = false;

    function handle(event: string, data: Record<string, string>) {
      if (event === "thinking") {
        setState((s) => ({ ...s, thinking: data.agent, writing: s.writing?.agent === data.agent ? s.writing : null }));
      } else if (event === "text") {
        setState((s) => ({
          ...s,
          writing: { agent: data.agent, text: (s.writing?.agent === data.agent ? s.writing.text : "") + (data.text ?? "") },
        }));
      } else if (event === "step" || event === "status") {
        setState((s) => ({ ...s, thinking: null, writing: null }));
        onChangeRef.current();
        if (event === "status" && FINISHED.has(data.status)) finished = true;
      }
    }

    async function connect() {
      const headers = authHeaders({ token: token!, organizationId: organization!.organization_id });
      const response = await fetch(`/api/v1/runs/${runId}/events`, { headers, signal: controller.signal });
      if (!response.ok || !response.body) throw new Error(`stream ${response.status}`);
      setState((s) => ({ ...s, connected: true }));
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value;
        let end;
        while ((end = buffer.indexOf("\n\n")) >= 0) {
          const frame = buffer.slice(0, end);
          buffer = buffer.slice(end + 2);
          let event = "message";
          let data = "";
          for (const line of frame.split("\n")) {
            if (line.startsWith("event: ")) event = line.slice(7);
            else if (line.startsWith("data: ")) data += line.slice(6);
          }
          if (data) handle(event, JSON.parse(data));
        }
      }
    }

    (async () => {
      // Reconnect after drops (e.g. the API restarted), until the run is finished.
      for (let attempt = 0; !finished && !controller.signal.aborted; attempt++) {
        try {
          await connect();
        } catch {
          // fall through to the retry delay; polling keeps the page current meanwhile
        }
        setState((s) => ({ ...s, connected: false }));
        if (finished || controller.signal.aborted) break;
        await new Promise((r) => setTimeout(r, Math.min(1000 * 2 ** attempt, 10000)));
      }
    })();

    return () => controller.abort();
  }, [runId, token, organization]);

  return state;
}
