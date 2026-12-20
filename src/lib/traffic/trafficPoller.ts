/**
 * Traffic polling lifecycle — interval management, timestamp tracking,
 * and the core poll loop that fetches indices from the backend.
 */

import { fetch as tauriFetch } from "@tauri-apps/plugin-http";
import { useSessionStore } from "../../stores/sessionStore";
import { useTrafficStore } from "../../stores/trafficStore";
import type { FlowIndex } from "../../types";
import { formatError, Logger } from "../logger";
import { fetchFlowDetail } from "./flowService";
import { getBackendPort } from "./portState";
import { forwardNotifications } from "./sessionReader";

export { getBackendPort } from "./portState";

let pollInterval: number | null = null;
let lastTimestamp = 0;
let lastId = "";
let isPolling = false;
let cursorGeneration = 0;
let writingId: string | undefined;
let needsRefresh = false;

export function setPollTimestamp(ts: number, id = "") {
  ++cursorGeneration;
  lastTimestamp = ts;
  lastId = id;
}

export function hasActivePoll(): boolean {
  return pollInterval !== null;
}

export function clearPollInterval() {
  if (pollInterval) {
    clearInterval(pollInterval);
    pollInterval = null;
  }
}

export function startPollInterval() {
  pollInterval = window.setInterval(pollTraffic, 500);
}

export function resetTimestamp() {
  writingId = undefined;
  needsRefresh = false;
  setPollTimestamp(0);
}

// A poll may have arrived while the live snapshot was in transit. Rewind
// when needed to fill that gap, but never skip outstanding breakpoints.
export function resumeLiveWindow(indices: FlowIndex[]) {
  const tail = indices[indices.length - 1];
  const ts = tail?.msg_ts ?? 0;
  const id = tail?.id ?? "";
  if (ts < lastTimestamp || (ts === lastTimestamp && id < lastId)) {
    setPollTimestamp(ts, id);
  }
}

export async function pollTraffic(): Promise<void> {
  if (isPolling) return;
  isPolling = true;
  const generation = cursorGeneration;
  const view = useTrafficStore.getState().viewGeneration;

  try {
    const pollUrl = `http://127.0.0.1:${getBackendPort()}/_relay/poll`;
    const params = new URLSearchParams({ since: String(lastTimestamp) });
    if (lastId) params.set("since_id", lastId);
    const response = await tauriFetch(`${pollUrl}?${params}`, {
      method: "GET",
      cache: "no-store",
    });

    if (!response.ok) needsRefresh = true;
    if (response.ok) {
      const data = await response.json();

      forwardNotifications(data.notifications);
      if (generation !== cursorGeneration) return;
      const activeId = data.writing_session_id;
      const switched = activeId && writingId && activeId !== writingId;
      if (typeof activeId === "string") writingId = activeId;
      if (switched || needsRefresh) {
        needsRefresh = false;
        useSessionStore.getState().fetchDbSessions(true);
      }
      if (switched) {
        // The old cursor may be ahead of the new session's first request.
        setPollTimestamp(0);
        return;
      }
      if (typeof data.server_ts === "number") {
        if (data.indices && Array.isArray(data.indices) && data.indices.length > 0) {
          const indices: FlowIndex[] = data.indices.map((idx: any) => ({
            id: idx.id,
            msg_ts: idx.msg_ts || 0,
            method: idx.method,
            url: idx.url,
            host: idx.host,
            path: idx.path,
            status: idx.status,
            httpVersion: idx.httpVersion || "",
            contentType: idx.contentType || "",
            startedDateTime: idx.startedDateTime,
            time: idx.time || 0,
            size: idx.size || 0,
            clientIp: idx.clientIp || "",
            appName: idx.appName || "",
            appDisplayName: idx.appDisplayName || "",
            pid: idx.pid ?? null,
            processName: idx.processName || "",
            hasError: idx.hasError,
            hasRequestBody: idx.hasRequestBody,
            hasResponseBody: idx.hasResponseBody,
            isWebsocket: idx.isWebsocket,
            isSse: idx.isSse === true,
            websocketFrameCount: idx.websocketFrameCount || 0,
            isIntercepted: idx.isIntercepted,
            hits: (idx.hits || []).map((h: any) => ({
              id: h.id || "",
              name: h.name || "",
              type: h.type || "unknown",
              status: h.status,
            })),
          }));

          const { dbSessions, showSessionId } = useSessionStore.getState();
          const writingSession = dbSessions.find((s) => s.is_active === 1);
          const isViewingCurrent =
            !showSessionId || showSessionId === (activeId ?? writingSession?.id);
          if (isViewingCurrent && view === useTrafficStore.getState().viewGeneration) {
            useTrafficStore.getState().addIndices(indices);
          }

          // Breakpoints belong to the live capture, even while browsing history.
          for (const idx of indices) {
            if (!idx.isIntercepted || useTrafficStore.getState().interceptedFlows.has(idx.id))
              continue;
            const flow = await fetchFlowDetail(idx.id);
            if (generation !== cursorGeneration) return;
            if (flow) useTrafficStore.getState().updateInterceptedFlow(idx.id, flow);
          }
        }

        if (view === useTrafficStore.getState().viewGeneration) {
          lastTimestamp = data.server_ts;
          lastId = typeof data.server_id === "string" ? data.server_id : "";
        }
      }
    } else if (response.status === 500) {
      try {
        const errorData = await response.json();
        Logger.error("Polling 500 Error:", errorData);
      } catch {
        const text = await response.text();
        Logger.error("Polling 500 Error Body:", text);
      }
    } else {
      Logger.error(`Polling error: ${response.status}`);
    }
  } catch (error) {
    needsRefresh = true;
    const errorMsg = formatError(error);
    if (!(errorMsg.includes("Load Failed") || errorMsg.includes("Connection refused"))) {
      Logger.error("Traffic Poll Failed:", {
        error: errorMsg,
        port: getBackendPort(),
        url: `http://127.0.0.1:${getBackendPort()}/_relay/poll`,
      });
    }
  } finally {
    isPolling = false;
  }
}
