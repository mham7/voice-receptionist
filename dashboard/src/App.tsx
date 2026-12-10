import { type FormEvent, useState } from "react";
import { type Call, type CallDetail, Unauthorized, useApi } from "./api";
import { CallView } from "./CallView";
import { formatTime, label } from "./format";

const TOKEN_KEY = "dashboard-token";

export function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem(TOKEN_KEY) ?? "");
  const signIn = (value: string) => {
    sessionStorage.setItem(TOKEN_KEY, value);
    setToken(value);
  };
  if (!token) return <SignIn onSubmit={signIn} />;
  return <Calls token={token} onSignOut={() => signIn("")} />;
}

function SignIn({ onSubmit }: { onSubmit: (token: string) => void }) {
  const [value, setValue] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (value.trim()) onSubmit(value.trim());
  };
  return (
    <main className="signin">
      <h1>Receptionist calls</h1>
      <form onSubmit={submit}>
        <label htmlFor="token">Dashboard token</label>
        <input
          id="token"
          type="password"
          autoComplete="current-password"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
        <button type="submit">Open dashboard</button>
      </form>
      <p>
        This is the <code>DASHBOARD_TOKEN</code> value in your <code>.env</code> file.
      </p>
    </main>
  );
}

function Calls({ token, onSignOut }: { token: string; onSignOut: () => void }) {
  const [selected, setSelected] = useState<number | null>(null);
  const list = useApi<Call[]>("/api/calls?limit=100", token);
  const detail = useApi<CallDetail>(
    selected === null ? null : `/api/calls/${selected}`,
    token,
  );

  return (
    <>
      <header>
        <h1>Receptionist calls</h1>
        <button type="button" onClick={onSignOut}>
          Sign out
        </button>
      </header>
      {list.error && (
        <p className="error" role="alert">
          {list.error.message}
          {list.error instanceof Unauthorized && " Sign out and try again."}
        </p>
      )}
      <main className="layout">
        <nav aria-label="Calls">
          {!list.data && !list.error && <p>Loading…</p>}
          {list.data?.length === 0 && <p>No calls yet. Try the simulator.</p>}
          <ul>
            {list.data?.map((call) => (
              <li key={call.id}>
                <button
                  type="button"
                  aria-current={call.id === selected}
                  onClick={() => setSelected(call.id)}
                >
                  <span>
                    <strong>{call.caller_phone || `${label(call.channel)} #${call.id}`}</strong>
                    <small>{formatTime(call.started_at)}</small>
                  </span>
                  <span className={`badge ${call.outcome}`}>{label(call.outcome)}</span>
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <section aria-live="polite">
          {selected === null && <p>Select a call to see its transcript.</p>}
          {detail.error && <p className="error">{detail.error.message}</p>}
          {detail.data && <CallView detail={detail.data} />}
        </section>
      </main>
    </>
  );
}
