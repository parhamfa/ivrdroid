import type { CallRecord } from "../types";

/** The caller fields calls and recordings share. */
export type CallerFields = Pick<CallRecord, "caller" | "caller_masked" | "origin_caller" | "caller_lookup_status">;

const WAITING: Record<string, string> = {
  pending: "looking up",
  hidden: "caller hidden",
  not_found: "caller not found",
  ambiguous: "caller unclear",
};

const WAITING_DETAIL: Record<string, string> = {
  pending: "Looking up. Reload in a minute.",
  hidden: "Hidden: the line's call report does not name the caller of this call",
  not_found: "Not in the line's call report",
  ambiguous: "Unclear: two callers reached the line in the same seconds",
};

/** Who called: the number the line's provider reported when there is one, otherwise what the tablet saw. */
export function callerText(item: CallerFields): string {
  return item.origin_caller ?? item.caller ?? item.caller_masked;
}

/** The line a call came through, as dialled locally; null for a direct call. */
export function viaLine(item: CallerFields): string | null {
  return item.caller_lookup_status ? lineLabel(item.caller ?? item.caller_masked) : null;
}

/** +98 21 1234 5678 reads as 021-1234-5678; anything else is left as it is. */
export function lineLabel(number: string): string {
  const tehran = /^\+9821(\d{4})(\d{4})$/.exec(number);
  if (tehran) return `021-${tehran[1]}-${tehran[2]}`;
  return /^\+98\d{10}$/.test(number) ? `0${number.slice(3)}` : number;
}

function tagText(item: CallerFields): string | null {
  if (!item.caller_lookup_status) return null;
  return item.origin_caller ? `via ${viaLine(item)}` : WAITING[item.caller_lookup_status] ?? null;
}

export function CallerTag({ item }: { item: CallerFields }) {
  const text = tagText(item);
  return text ? <span className="status-pill status-pill--muted caller-tag">{text}</span> : null;
}

export function CallerNumber({ item }: { item: CallerFields }) {
  return <>{callerText(item)}<CallerTag item={item} /></>;
}

/** The Caller row of a details list, plus the line it came through or why the caller is not known. */
export function CallerDetailRows({ item }: { item: CallerFields }) {
  const status = item.caller_lookup_status;
  return <>
    <div><dt>Caller</dt><dd>{callerText(item)}</dd></div>
    {status && item.origin_caller ? <div><dt>Came through</dt><dd>{viaLine(item)}</dd></div> : null}
    {status && !item.origin_caller ? <div><dt>Real caller</dt><dd>{WAITING_DETAIL[status] ?? "Unknown"}</dd></div> : null}
  </>;
}
