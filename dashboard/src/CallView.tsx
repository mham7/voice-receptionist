import type { CallDetail, ToolCall, Turn } from "./api";
import { formatTime, label } from "./format";

type Item = { at: string; key: string } & ({ turn: Turn } | { tool: ToolCall });

export function CallView({ detail }: { detail: CallDetail }) {
  const { call, turns, tool_calls } = detail;
  const replies = turns.filter((t) => t.total_ms !== null);
  const timeline: Item[] = [
    ...turns.map((turn) => ({ at: turn.created_at, key: `t${turn.id}`, turn })),
    ...tool_calls.map((tool) => ({ at: tool.created_at, key: `c${tool.id}`, tool })),
  ].sort((a, b) => a.at.localeCompare(b.at));

  return (
    <>
      <h2>
        Call #{call.id} <span className={`badge ${call.outcome}`}>{label(call.outcome)}</span>
      </h2>
      <dl className="facts">
        <div>
          <dt>Started</dt>
          <dd>{formatTime(call.started_at)}</dd>
        </div>
        <div>
          <dt>Source</dt>
          <dd>{label(call.channel)}</dd>
        </div>
        <div>
          <dt>Median first audio</dt>
          <dd>{median(replies.map((t) => t.first_audio_ms))}</dd>
        </div>
        <div>
          <dt>Median reply total</dt>
          <dd>{median(replies.map((t) => t.total_ms))}</dd>
        </div>
      </dl>
      {call.transfer_reason && <p>Transfer reason: {call.transfer_reason}</p>}
      <ol className="timeline">
        {timeline.map((item) =>
          "turn" in item ? (
            <TurnRow key={item.key} turn={item.turn} />
          ) : (
            <ToolRow key={item.key} tool={item.tool} />
          ),
        )}
      </ol>
    </>
  );
}

function TurnRow({ turn }: { turn: Turn }) {
  const timings = [
    turn.llm_first_token_ms !== null && `model first token ${turn.llm_first_token_ms} ms`,
    turn.first_audio_ms !== null && `first audio ${turn.first_audio_ms} ms`,
    turn.total_ms !== null && `total ${turn.total_ms} ms`,
    turn.confidence !== null && `confidence ${Math.round(turn.confidence * 100)}%`,
    turn.interrupted && "interrupted by caller",
  ].filter(Boolean);
  return (
    <li className={`turn ${turn.role}`}>
      <strong>{label(turn.role)}</strong>
      <p>{turn.text}</p>
      {timings.length > 0 && <small>{timings.join(" · ")}</small>}
    </li>
  );
}

function ToolRow({ tool }: { tool: ToolCall }) {
  return (
    <li className="tool">
      <details>
        <summary>
          <code>{tool.name}</code> {tool.ok ? "succeeded" : "rejected"} ({tool.duration_ms} ms)
        </summary>
        <pre>
          {tool.arguments}
          {"\n→ "}
          {tool.result}
        </pre>
      </details>
    </li>
  );
}

function median(values: (number | null)[]): string {
  const sorted = values.filter((v): v is number => v !== null).sort((a, b) => a - b);
  if (sorted.length === 0) return "n/a";
  const middle = Math.floor(sorted.length / 2);
  const value =
    sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
  return `${Math.round(value)} ms`;
}
