import { afterEach, expect, it, vi } from "vitest";
import { notify } from "../notify";
import { type ImportPollingSessionState, startImportPolling } from "./importPolling";

vi.mock("../notify", () => ({ notify: { success: vi.fn(), error: vi.fn() } }));
afterEach(() => {
  vi.useRealTimers();
});

it("reads refreshed metadata without overlapping polls or switching back from another view", async () => {
  vi.useFakeTimers();
  let finish!: () => void;
  const fetchDbSessions = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const switchDbSession = vi.fn();
  let state: ImportPollingSessionState = {
    fetchDbSessions,
    switchDbSession,
    loading: false,
    showSessionId: "new",
    dbSessions: [{ id: "new", metadata: { status: "importing" } }],
  };
  startImportPolling(() => state, "new", "done", "failed");
  await vi.advanceTimersByTimeAsync(4000);
  expect(fetchDbSessions).toHaveBeenCalledOnce();
  state = {
    ...state,
    showSessionId: "other",
    dbSessions: [{ id: "new", metadata: { status: "ready" } }],
  };
  finish();
  await vi.advanceTimersByTimeAsync(3000);
  expect(switchDbSession).not.toHaveBeenCalled();
  expect(notify.success).toHaveBeenCalledWith("done");
  expect(fetchDbSessions).toHaveBeenCalledOnce();
});
