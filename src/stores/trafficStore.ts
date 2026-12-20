/**
 * Traffic Store - Memory Optimized
 *
 * FlowIndex: lightweight metadata always in memory
 * FlowDetail: full data loaded on demand with LRU cache (~95% memory reduction)
 */

import { create } from "zustand";
import { fetchFlowDetail } from "../lib/traffic";
import { mergeFlowIndices } from "../lib/traffic/mergeIndices";
import type { Flow, FlowIndex } from "../types";

// ==================== Type Definitions ====================

interface TrafficStoreConfig {
  maxDetailCache: number; // Maximum cached details (default: 100)
  prefetchCount: number; // Prefetch count for visible area (default: 10)
}

interface TrafficStore {
  // ========== State ==========

  /** Flow indices - lightweight metadata for list display */
  indices: FlowIndex[];
  viewGeneration: number;

  /** Detail cache - LRU cached full flow data */
  detailCache: Map<string, Flow>;
  cacheOrder: string[];

  /** Intercepted flows - full data for breakpoint modal */
  interceptedFlows: Map<string, Flow>;

  /** Currently selected flow */
  selectedFlow: Flow | null;
  selectedLoading: boolean;

  /** Active search filter text */
  filterText: string;
  setFilterText: (text: string) => void;

  /** Configuration */
  config: TrafficStoreConfig;

  // ========== Actions ==========

  /** Add indices (from polling) */
  addIndices: (indices: FlowIndex[]) => void;

  /** Add single index */
  addIndex: (index: FlowIndex) => void;

  /** Load flow detail (with caching) */
  loadDetail: (id: string, forceRefresh?: boolean) => Promise<Flow | null>;

  /** Prefetch details for visible area */
  prefetchDetails: (ids: string[]) => void;

  /** Select flow */
  selectFlow: (id: string | null) => void;

  /** Clear local state only (for switching sessions) */
  clearLocal: (keepBreakpoints?: boolean) => void;

  /** Get flow IDs (for compatibility) */
  getFlowIds: () => string[];

  /** Update intercepted flow */
  updateInterceptedFlow: (id: string, flow: Flow | null) => void;

  /** Get intercepted flows as array */
  getInterceptedFlows: () => Flow[];
}

// ==================== Store Implementation ====================

// Maximum number of flow indices kept in memory.
// Beyond this, oldest entries are evicted to prevent unbounded growth.
const MAX_INDICES = 50000;

// Generation counter for selectFlow — prevents stale async responses from
// overwriting the result of a more recent selection.
let selectGeneration = 0;
const pendingDetails = new Map<string, Promise<Flow | null>>();

export const useTrafficStore = create<TrafficStore>((set, get) => ({
  // ========== Initial State ==========
  indices: [],
  viewGeneration: 0,
  detailCache: new Map(),
  cacheOrder: [],
  interceptedFlows: new Map(),
  selectedFlow: null,
  selectedLoading: false,
  filterText: "",
  setFilterText: (filterText) => set({ filterText }),
  config: {
    maxDetailCache: 100,
    prefetchCount: 10,
  },

  // ========== Actions ==========

  addIndices: (newIndices) => {
    set((state) => {
      const indices = mergeFlowIndices(state.indices, newIndices, MAX_INDICES);
      if (indices === state.indices) return state;
      return { indices };
    });
  },

  addIndex: (index) => {
    get().addIndices([index]);
  },

  loadDetail: async (id, forceRefresh = false) => {
    const { detailCache, cacheOrder, config } = get();

    // Check cache (unless force refresh)
    if (!forceRefresh && detailCache.has(id)) {
      const cachedFlow = detailCache.get(id)!;
      // Don't cache WebSocket flows - they need to be refreshed to show new frames
      if (!(cachedFlow._rc?.isWebsocket || cachedFlow._rc?.isSse)) {
        // Update LRU order
        set({
          cacheOrder: [...cacheOrder.filter((x) => x !== id), id],
        });
        return cachedFlow;
      }
    }

    const existing = pendingDetails.get(id);
    if (existing && !forceRefresh) return existing;
    const generation = get().viewGeneration;
    const request = fetchFlowDetail(id)
      .then((flow) => {
        if (generation !== get().viewGeneration) return null;
        if (!flow || flow._rc?.isWebsocket || flow._rc?.isSse || flow._rc?.intercept?.intercepted) {
          return flow;
        }
        if (pendingDetails.get(id) !== request) return null;
        set((state) => {
          const newCache = new Map(state.detailCache);
          const newOrder = [...state.cacheOrder.filter((key) => key !== id), id];
          newCache.set(id, flow);
          while (newOrder.length > config.maxDetailCache) newCache.delete(newOrder.shift()!);
          return { detailCache: newCache, cacheOrder: newOrder };
        });
        return flow;
      })
      .finally(() => {
        if (pendingDetails.get(id) === request) pendingDetails.delete(id);
      });
    pendingDetails.set(id, request);
    return request;
  },

  prefetchDetails: async (ids) => {
    const { detailCache, config, viewGeneration } = get();

    // Only prefetch if not already cached
    const toPrefetch = ids.filter((id) => !detailCache.has(id)).slice(0, config.prefetchCount);

    for (const id of toPrefetch) {
      if (viewGeneration !== get().viewGeneration) return;
      await get().loadDetail(id);
    }
  },

  selectFlow: async (id) => {
    if (!id) {
      // Increment generation so any in-flight request for the previous flow
      // finds a mismatched counter and discards its result.
      ++selectGeneration;
      set({ selectedFlow: null, selectedLoading: false });
      return;
    }

    const generation = ++selectGeneration;
    set({ selectedLoading: true });
    try {
      const flow = await get().loadDetail(id);
      if (generation === selectGeneration) set({ selectedFlow: flow });
    } finally {
      if (generation === selectGeneration) set({ selectedLoading: false });
    }
  },

  clearLocal: (keepBreakpoints = false) => {
    ++selectGeneration;
    pendingDetails.clear();
    set((state) => ({
      viewGeneration: state.viewGeneration + 1,
      indices: [],
      detailCache: new Map(),
      cacheOrder: [],
      interceptedFlows: keepBreakpoints ? state.interceptedFlows : new Map(),
      selectedFlow: null,
      selectedLoading: false,
    }));
  },

  getFlowIds: () => {
    return get().indices.map((i) => i.id);
  },

  updateInterceptedFlow: (id, flow) => {
    set((state) => {
      const newMap = new Map(state.interceptedFlows);
      if (flow) {
        newMap.set(id, flow);
      } else {
        newMap.delete(id);
      }
      return { interceptedFlows: newMap };
    });
  },

  getInterceptedFlows: () => {
    return Array.from(get().interceptedFlows.values());
  },
}));
