import { cleanup, fireEvent, render as renderUI, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api, ApiError } from "../api";
import { DEFAULT_DISPLAY_SETTINGS } from "../display";
import { DisplaySettingsProvider } from "../displaySettings";
import type { CallerLookupSettings } from "../types";
import { CallerLookupSettingsCard } from "./CallerLookupSettingsCard";

vi.mock("../api", async (original) => ({
  ApiError: (await original<typeof import("../api")>()).ApiError,
  api: { displaySettings: vi.fn(), callerLookup: vi.fn(), saveCallerLookup: vi.fn(), testCallerLookup: vi.fn(), retryCallerLookup: vi.fn() },
}));

const render = (ui: ReactNode) => renderUI(<DisplaySettingsProvider>{ui}</DisplaySettingsProvider>);
const fresh: CallerLookupSettings = {
  enabled: false, lines: [], token_configured: false,
  counts: { pending: 0, matched: 0, hidden: 0, not_found: 0, ambiguous: 0 },
  last_check_at: null, last_check_status: null, updated_at: "2026-12-08T08:00:00Z", updated_by: "owner@example.com",
};
const running: CallerLookupSettings = {
  ...fresh, enabled: true, lines: ["+982100000000"], token_configured: true,
  counts: { pending: 0, matched: 49, hidden: 41, not_found: 4, ambiguous: 2 },
  last_check_at: "2026-12-08T09:00:00Z", last_check_status: "ok",
};

beforeEach(() => { vi.mocked(api.displaySettings).mockResolvedValue({ ...DEFAULT_DISPLAY_SETTINGS }); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.clearAllMocks(); });

it("saves the line and the token, then forgets the typed token", async () => {
  vi.mocked(api.callerLookup).mockResolvedValue(fresh);
  vi.mocked(api.saveCallerLookup).mockResolvedValue({ ...running, counts: { pending: 96, matched: 0, hidden: 0, not_found: 0, ambiguous: 0 }, last_check_at: null, last_check_status: null });
  render(<CallerLookupSettingsCard />);
  expect(await screen.findByText(/has not asked Daftareshoma yet/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Test connection" }).hasAttribute("disabled")).toBe(true);

  fireEvent.click(screen.getByRole("checkbox", { name: /Look up the real caller/ }));
  fireEvent.change(screen.getByLabelText(/Line number/), { target: { value: "021 0000 0000" } });
  const token = screen.getByLabelText(/Daftareshoma API token/) as HTMLInputElement;
  expect(token.type).toBe("password");
  fireEvent.change(token, { target: { value: "made-up-token" } });
  fireEvent.click(screen.getByRole("button", { name: "Save caller lookup" }));

  await waitFor(() => expect(api.saveCallerLookup).toHaveBeenCalledWith({ enabled: true, lines: ["021 0000 0000"], token: "made-up-token" }));
  expect(await screen.findByText(/are being looked up/)).toBeTruthy();
  expect(screen.getByRole("group", { name: "Caller lookup progress" }).textContent).toContain("96 looking up");
  expect((screen.getByLabelText(/Daftareshoma API token/) as HTMLInputElement).value).toBe("");
  expect((screen.getByLabelText(/Line number/) as HTMLInputElement).value).toBe("+982100000000");
});

it("refuses a line that is not a full number without calling the server", async () => {
  vi.mocked(api.callerLookup).mockResolvedValue(fresh);
  render(<CallerLookupSettingsCard />);
  fireEvent.change(await screen.findByLabelText(/Line number/), { target: { value: "7753" } });
  fireEvent.click(screen.getByRole("button", { name: "Save caller lookup" }));
  expect(await screen.findByText(/full number with its area code/)).toBeTruthy();
  expect(api.saveCallerLookup).not.toHaveBeenCalled();
});

it("shows the counts, the last check, and why a test failed", async () => {
  vi.mocked(api.callerLookup).mockResolvedValue(running);
  vi.mocked(api.testCallerLookup).mockRejectedValueOnce(new ApiError("Token rejected. Create a new token in the Daftareshoma portal and save it here.", 400));
  vi.mocked(api.testCallerLookup).mockResolvedValueOnce(running);
  render(<CallerLookupSettingsCard />);
  const status = await screen.findByRole("group", { name: "Caller lookup progress" });
  expect(status.textContent).toContain("0 looking up · 49 matched · 41 hidden · 4 not found · 2 unclear");
  expect(status.textContent).toMatch(/Last check: .* · OK/);
  expect(screen.getByRole("button", { name: "Save caller lookup" }).hasAttribute("disabled")).toBe(true);

  fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
  expect(await screen.findByText(/Token rejected/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
  expect(await screen.findByText("Connected. Daftareshoma answered.")).toBeTruthy();
});

it("sends unresolved calls back for another try", async () => {
  vi.mocked(api.callerLookup).mockResolvedValue(running);
  vi.mocked(api.retryCallerLookup).mockResolvedValue({ ...running, counts: { pending: 47, matched: 49, hidden: 0, not_found: 0, ambiguous: 0 } });
  render(<CallerLookupSettingsCard />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry 47 unresolved" }));
  expect(await screen.findByText(/queued for another try/)).toBeTruthy();
  expect(screen.getByRole("group", { name: "Caller lookup progress" }).textContent).toContain("47 looking up");
  expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
});

it("says waiting, not looking up, while lookup is off", async () => {
  vi.mocked(api.callerLookup).mockResolvedValue({ ...running, enabled: false, counts: { pending: 12, matched: 49, hidden: 41, not_found: 4, ambiguous: 2 } });
  render(<CallerLookupSettingsCard />);
  const status = await screen.findByRole("group", { name: "Caller lookup progress" });
  expect(status.textContent).toContain("12 waiting · 49 matched · 41 hidden · 4 not found · 2 unclear");
  expect(status.textContent).not.toContain("looking up");
  fireEvent.click(screen.getByRole("checkbox", { name: /Look up the real caller/ }));
  expect(status.textContent).toContain("12 waiting");
});

it("tells a rejected token apart from an outage in the status line", async () => {
  vi.mocked(api.callerLookup).mockResolvedValue({ ...running, last_check_status: "token_rejected" });
  render(<CallerLookupSettingsCard />);
  expect((await screen.findByRole("group", { name: "Caller lookup progress" })).textContent).toContain("Token rejected");
});
