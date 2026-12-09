import { PhoneForwarded } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api";
import { Button, ErrorState, Field, Loading, SuccessMessage } from "../components/ui";
import { useDateFormatter } from "../displaySettings";
import { useRemote } from "../hooks";
import type { CallerLookupSettings } from "../types";

const CHECKS: Record<NonNullable<CallerLookupSettings["last_check_status"]>, string> = {
  ok: "OK",
  token_rejected: "Token rejected. Create a new token in the Daftareshoma portal and save it here.",
  unreachable: "Could not reach Daftareshoma. The server keeps trying.",
  unexpected: "Daftareshoma answered in a form this server does not understand.",
  incomplete: "Daftareshoma's report was cut off. The server keeps trying.",
};

function parseLines(value: string): string[] {
  return value.split(/[,;\n]+/).map((item) => item.trim()).filter((item) => item.length > 0);
}

function isFullNumber(value: string): boolean {
  return /^\+?[\d\s()-]+$/.test(value) && value.replace(/\D/g, "").length >= 10;
}

export function CallerLookupSettingsCard() {
  const formatDate = useDateFormatter();
  const remote = useRemote(api.callerLookup, []);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [lines, setLines] = useState<string | null>(null);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const data = remote.data;
  const waiting = Boolean(data?.enabled && data.counts.pending > 0);
  useEffect(() => {
    if (!waiting) return;
    let active = true;
    const interval = window.setInterval(() => {
      void api.callerLookup().then((value) => { if (active) remote.setData(value); }).catch(() => {});
    }, 10_000);
    return () => { active = false; window.clearInterval(interval); };
  }, [waiting, remote.setData]);

  const act = async (work: () => Promise<CallerLookupSettings>, done: string, failed: string) => {
    setBusy(true); setError(null); setMessage(null);
    try { remote.setData(await work()); setMessage(done); return true; }
    catch (reason) { setError(reason instanceof Error ? reason.message : failed); return false; }
    finally { setBusy(false); }
  };
  const dirty = enabled !== null || lines !== null || token !== "";
  const save = async () => {
    if (!data) return;
    const wanted = parseLines(lines ?? data.lines.join(", "));
    if (!wanted.every(isFullNumber)) {
      setMessage(null);
      setError("Enter the line as a full number with its area code, for example 021 1234 5678.");
      return;
    }
    const on = enabled ?? data.enabled;
    const saved = await act(
      () => api.saveCallerLookup({ enabled: on, lines: wanted, token: token || null }),
      on ? "Caller lookup saved. Calls that came through the line are being looked up; the counts below update on their own." : "Caller lookup saved. It is off: the server does not contact Daftareshoma.",
      "Could not save caller lookup.",
    );
    if (saved) { setEnabled(null); setLines(null); setToken(""); }
  };
  const unresolved = data ? data.counts.hidden + data.counts.not_found + data.counts.ambiguous : 0;

  return <section className="surface settings-section" id="caller-lookup">
    <header><div><h2>Caller lookup <span className="status-pill status-pill--muted">Effective immediately</span></h2><p>A call forwarded by a Daftareshoma line reaches the tablet with the line's own number. The server asks Daftareshoma who really called and shows that number, tagged with the line it came through. Daftareshoma's report leaves the caller out of some calls; those are tagged "caller hidden".</p></div><PhoneForwarded size={23} /></header>
    {remote.error ? <ErrorState message={remote.error} retry={remote.refresh} /> : !data ? <Loading label="Loading caller lookup settings" /> : <>
      {error ? <ErrorState message={error} /> : null}
      {message ? <SuccessMessage>{message}</SuccessMessage> : null}
      <label className="toggle-row">
        <input type="checkbox" checked={enabled ?? data.enabled} disabled={busy} onChange={(event) => { setEnabled(event.target.checked); setMessage(null); }} />
        <span className="toggle" aria-hidden="true" />
        <span><strong>Look up the real caller</strong><small>{(enabled ?? data.enabled) ? "On · about a minute after a forwarded call ends" : "Off · forwarded calls show the line's number"}</small></span>
      </label>
      <div className="settings-form-grid">
        <Field label="Line number" hint="The number your callers dial. Separate several lines with commas.">
          <input value={lines ?? data.lines.join(", ")} disabled={busy} placeholder="021 1234 5678" inputMode="tel" onChange={(event) => { setLines(event.target.value); setMessage(null); }} />
        </Field>
        <Field label="Daftareshoma API token" hint={data.token_configured ? "The saved token is kept if this is left blank." : "Create it in the Daftareshoma portal with access to the call report only."}>
          <input type="password" autoComplete="new-password" value={token} disabled={busy} placeholder={data.token_configured ? "Token configured" : ""} onChange={(event) => { setToken(event.target.value); setMessage(null); }} />
        </Field>
      </div>
      <p className="inspector-note" role="group" aria-label="Caller lookup progress">
        <span>
          <strong>{data.counts.pending}</strong> {data.enabled ? "looking up" : "waiting"} · <strong>{data.counts.matched}</strong> matched · <strong>{data.counts.hidden}</strong> hidden · <strong>{data.counts.not_found}</strong> not found · <strong>{data.counts.ambiguous}</strong> unclear.{" "}
          {data.last_check_at && data.last_check_status ? `Last check: ${formatDate(data.last_check_at)} · ${CHECKS[data.last_check_status] ?? data.last_check_status}` : "The server has not asked Daftareshoma yet."}
        </span>
      </p>
      <div className="settings-actions">
        {unresolved > 0 ? <Button variant="secondary" disabled={busy || !data.enabled} onClick={() => void act(api.retryCallerLookup, "Unresolved calls are queued for another try.", "Could not queue the calls.")}>Retry {unresolved} unresolved</Button> : null}
        <Button variant="secondary" disabled={busy || dirty || !data.token_configured} onClick={() => void act(api.testCallerLookup, "Connected. Daftareshoma answered.", "The connection test failed.")}>Test connection</Button>
        <Button disabled={busy || !dirty} onClick={() => void save()}>Save caller lookup</Button>
      </div>
    </>}
  </section>;
}
