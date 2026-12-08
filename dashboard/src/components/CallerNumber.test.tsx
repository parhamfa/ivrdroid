import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { CallerDetailRows, CallerNumber, callerText, lineLabel, viaLine, type CallerFields } from "./CallerNumber";

const LINE = "+982100000000";
const direct: CallerFields = { caller: "+985100000000", caller_masked: "+98-***-0000" };
const forwarded: CallerFields = { caller: LINE, caller_masked: "+98-***-0000", origin_caller: "+989120000001", caller_lookup_status: "matched" };

afterEach(cleanup);

it("shows a direct call exactly as before", () => {
  const { container } = render(<CallerNumber item={direct} />);
  expect(container.textContent).toBe("+985100000000");
  expect(viaLine(direct)).toBeNull();
  expect(callerText({ caller: null, caller_masked: "Unknown" })).toBe("Unknown");
});

it("shows the real caller and the line it came through", () => {
  render(<CallerNumber item={forwarded} />);
  expect(screen.getByText("via 021-0000-0000")).toBeTruthy();
  expect(callerText(forwarded)).toBe("+989120000001");
  expect(viaLine(forwarded)).toBe("021-0000-0000");
});

it.each([
  ["pending", "looking up"],
  ["hidden", "caller hidden"],
  ["not_found", "caller not found"],
  ["ambiguous", "caller unclear"],
] as const)("keeps the line's number while the caller is %s", (status, tag) => {
  const item: CallerFields = { ...forwarded, origin_caller: null, caller_lookup_status: status };
  const { container } = render(<CallerNumber item={item} />);
  expect(container.textContent).toBe(`${LINE}${tag}`);
  expect(callerText(item)).toBe(LINE);
});

it("adds the line to a details list only for a forwarded call", () => {
  const { container, rerender } = render(<dl><CallerDetailRows item={direct} /></dl>);
  expect(container.textContent).toBe("Caller+985100000000");
  rerender(<dl><CallerDetailRows item={forwarded} /></dl>);
  expect(container.textContent).toBe("Caller+989120000001Came through021-0000-0000");
  rerender(<dl><CallerDetailRows item={{ ...forwarded, origin_caller: null, caller_lookup_status: "not_found" }} /></dl>);
  expect(container.textContent).toBe(`Caller${LINE}Real callerNot in the line's call report`);
  rerender(<dl><CallerDetailRows item={{ ...forwarded, origin_caller: null, caller_lookup_status: "hidden" }} /></dl>);
  expect(container.textContent).toBe(`Caller${LINE}Real callerHidden: the line's call report does not name the caller of this call`);
});

it("writes a line the way it is dialled", () => {
  expect(lineLabel("+982100000000")).toBe("021-0000-0000");
  expect(lineLabel("+985100000000")).toBe("05100000000");
  expect(lineLabel("+15551234567")).toBe("+15551234567");
});
