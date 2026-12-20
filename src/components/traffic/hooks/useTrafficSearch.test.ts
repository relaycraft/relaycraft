import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { searchFlowContent } from "../../../lib/traffic";
import type { FlowIndex } from "../../../types";
import { useTrafficSearch } from "./useTrafficSearch";

vi.mock("../../../lib/traffic", () => ({ searchFlowContent: vi.fn() }));

const search = vi.mocked(searchFlowContent);
const row = (id: string) => ({ id, method: "GET", url: "https://example.test" }) as FlowIndex;
const base = {
  indices: [row("old"), row("missing")],
  filterText: "body:Hit !body:deny header:Example",
  onlyMatched: false,
  isRegex: false,
  caseSensitive: true,
  sessionId: "history",
};

describe("content search coverage", () => {
  beforeEach(() => search.mockReset());

  it("checks loaded rows and only rechecks new indices", async () => {
    search
      .mockResolvedValueOnce({ checked: ["old"], matches: ["old"] })
      .mockResolvedValueOnce({ checked: ["next"], matches: ["next"] });
    const { result, rerender } = renderHook(useTrafficSearch, { initialProps: base });
    await waitFor(() => expect(result.current.bodySearching).toBe(false));
    expect(result.current.filteredIndices).toEqual([base.indices[0]]);
    expect(result.current.coverage).toEqual({ checked: 1, candidates: 2 });
    expect(search.mock.calls[0][0].response[1].negative).toBe(true);
    expect(search.mock.calls[0].slice(1, 4)).toEqual([["old", "missing"], "history", true]);
    rerender({ ...base, indices: [...base.indices, row("next")] });
    await waitFor(() => expect(result.current.filteredIndices).toHaveLength(2));
    expect(search.mock.calls[1][1]).toEqual(["next"]);
  });

  it("distinguishes a failed scan from zero matches and supports retry", async () => {
    search
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({ checked: ["old"], matches: [] });
    const { result } = renderHook(useTrafficSearch, { initialProps: base });
    await waitFor(() => expect(result.current.searchFailed).toBe(true));
    act(() => result.current.retry());
    await waitFor(() => expect(result.current.coverage?.checked).toBe(1));
    expect(result.current.searchFailed).toBe(false);
  });

  it("clears loading state and ignores results for a previous session", async () => {
    let resolve!: (value: { checked: string[]; matches: string[] }) => void;
    search.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    const { result, rerender } = renderHook(useTrafficSearch, { initialProps: base });
    expect(result.current.bodySearching).toBe(true);
    rerender({ ...base, filterText: "", sessionId: "next" });
    expect(search.mock.calls[0][4].aborted).toBe(true);
    await act(async () => resolve({ checked: ["old"], matches: [] }));
    expect(result.current.filteredIndices).toEqual(base.indices);
    expect(result.current.bodySearching).toBe(false);
    expect(result.current.coverage).toBeNull();
  });
});
