import { useEffect, useMemo, useRef, useState } from "react";
import { matchFlow, parseFilter } from "../../../lib/filterParser";
import { searchFlowContent } from "../../../lib/traffic";
import type { FlowIndex } from "../../../types";

interface UseTrafficSearchOptions {
  indices: FlowIndex[];
  pausedIndices?: FlowIndex[] | null;
  filterText: string;
  onlyMatched: boolean;
  isRegex: boolean;
  caseSensitive: boolean;
  sessionId: string | null;
}

const SEARCH_WINDOW = 5000;
const BATCH_SIZE = 200;

export function useTrafficSearch({
  indices,
  pausedIndices,
  filterText,
  onlyMatched,
  isRegex,
  caseSensitive,
  sessionId,
}: UseTrafficSearchOptions) {
  const criteria = useMemo(() => parseFilter(filterText), [filterText]);
  const source = pausedIndices ?? indices;
  const candidates = useMemo(() => {
    if (!(filterText || onlyMatched)) return source;
    const shallow = { ...criteria, body: [], reqbody: [], header: [] };
    return source.filter(
      (idx) =>
        (!onlyMatched || !!idx.hits?.length) &&
        (!filterText || matchFlow(idx, shallow, isRegex, caseSensitive)),
    );
  }, [source, criteria, filterText, onlyMatched, isRegex, caseSensitive]);

  const [attempt, setAttempt] = useState(0);
  const query = useMemo(() => {
    const { body, reqbody, header } = criteria;
    if (!(body.length || reqbody.length || header.length)) return null;
    return {
      filters: { response: body, request: reqbody, header },
      sessionId,
      caseSensitive,
      attempt,
    };
  }, [criteria, sessionId, caseSensitive, attempt]);

  // Keep results only for the current query. Replaced indices are new objects
  // and will be checked again, even for a stream with an unchanged flow ID.
  const [state, setState] = useState<{
    query: typeof query;
    results: Map<FlowIndex, boolean | null>;
    failed: boolean;
  } | null>(null);
  const active = query && state?.query === query ? state : null;
  const pending = useRef<AbortController | null>(null);
  const window = useMemo(
    () => (query ? candidates.slice(-SEARCH_WINDOW) : []),
    [candidates, query],
  );
  const remaining = useMemo(
    () => window.filter((idx) => !active?.results.has(idx)),
    [window, active],
  );

  useEffect(() => {
    if (!query) setState(null);
    return () => {
      pending.current?.abort();
      pending.current = null;
    };
  }, [query]);

  useEffect(() => {
    if (!query || pending.current || !remaining.length || active?.failed) return;
    const controller = new AbortController();
    pending.current = controller;
    const batch = remaining.slice(0, BATCH_SIZE);
    const results = new Map(active?.results);
    if (results.size + batch.length > SEARCH_WINDOW) {
      const current = new Set(window);
      for (const item of results.keys()) if (!current.has(item)) results.delete(item);
    }
    searchFlowContent(
      query.filters,
      batch.map((idx) => idx.id),
      query.sessionId,
      query.caseSensitive,
      controller.signal,
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        const checked = new Set(data.checked);
        const matches = new Set(data.matches);
        for (const idx of batch) {
          results.set(idx, checked.has(idx.id) ? matches.has(idx.id) : null);
        }
        pending.current = null;
        setState({ query, results, failed: false });
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        pending.current = null;
        setState({ query, results, failed: true });
      });
  }, [query, remaining, active, window]);

  const filteredIndices = useMemo(
    () => (query ? window.filter((idx) => active?.results.get(idx) === true) : candidates),
    [query, window, active, candidates],
  );
  const checked = window.reduce(
    (n, idx) => n + Number(typeof active?.results.get(idx) === "boolean"),
    0,
  );
  return {
    filteredIndices,
    bodySearching: remaining.length > 0 && !active?.failed,
    searchFailed: !!active?.failed,
    coverage: query ? { checked, candidates: candidates.length } : null,
    retry: () => setAttempt((value) => value + 1),
  };
}
