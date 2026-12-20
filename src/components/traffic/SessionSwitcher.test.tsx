import { act, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { SessionSwitcher } from "./SessionSwitcher";

const fetchDbSessions = vi.hoisted(() => vi.fn());
vi.mock("../../stores/sessionStore", () => ({
  useSessionStore: (selector: (s: object) => unknown) =>
    selector({ dbSessions: [], fetchDbSessions }),
}));
vi.mock("../../stores/proxyStore", () => ({ useProxyStore: () => true }));
vi.mock("../../stores/uiStore", () => ({ useUIStore: () => vi.fn() }));
vi.mock("../common/Tooltip", () => ({
  Tooltip: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (s: string) => s }) }));

afterEach(() => {
  vi.useRealTimers();
});

it("refreshes on open and avoids full statistics every two seconds while closed", () => {
  vi.useFakeTimers();
  const { unmount } = render(<SessionSwitcher />);
  expect(fetchDbSessions).toHaveBeenCalledOnce();
  act(() => vi.advanceTimersByTime(600000));
  expect(fetchDbSessions).toHaveBeenCalledTimes(21);
  const trigger = screen.getByRole("button");
  fireEvent.click(trigger);
  expect(fetchDbSessions).toHaveBeenCalledTimes(22);
  act(() => vi.advanceTimersByTime(4000));
  expect(fetchDbSessions).toHaveBeenCalledTimes(24);
  fireEvent.click(trigger);
  act(() => vi.advanceTimersByTime(4000));
  expect(fetchDbSessions).toHaveBeenCalledTimes(24);
  unmount();
  act(() => vi.advanceTimersByTime(60000));
  expect(fetchDbSessions).toHaveBeenCalledTimes(24);
});
