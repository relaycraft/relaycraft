import { open, save } from "@tauri-apps/plugin-dialog";

import { fetch as tauriFetch } from "@tauri-apps/plugin-http";
import i18next from "i18next";
import { create } from "zustand";
import { Logger } from "../lib/logger";
import { notify } from "../lib/notify";
import { startImportPolling } from "../lib/session/importPolling";
import { resumeLiveWindow } from "../lib/traffic";
import { readSessionSummaries, readSessionWindow } from "../lib/traffic/sessionReader";
import type { Session, SessionMetadata } from "../types/session";
import { useSettingsStore } from "./settingsStore";
import { useTrafficStore } from "./trafficStore";

// Database session type (from backend)
export interface DbSessionMetadata extends Partial<SessionMetadata> {
  type?: string;
  status?: "importing" | "ready" | "error" | string;
  error_message?: string;
  [key: string]: unknown;
}

export interface DbSession {
  id: string;
  name: string;
  description?: string;
  metadata?: DbSessionMetadata;
  created_at: number;
  updated_at: number;
  flow_count: number;
  total_size: number;
  is_active: number;
}

interface SessionStore {
  currentSession: Session | null;
  loading: boolean;
  // Database sessions
  dbSessions: DbSession[];
  showSessionId: string | null; // Which session to display (can be different from writing session)
  loadingSessions: boolean;

  saveSession: (name: string, description?: string) => Promise<void>;
  loadSession: () => Promise<void>;
  exportHar: () => Promise<void>;
  importHar: () => Promise<void>;
  closeSession: () => void;
  // Database session management
  fetchDbSessions: (afterChange?: boolean) => Promise<void>;
  switchDbSession: (sessionId: string) => Promise<void>;
  deleteDbSession: (sessionId: string) => Promise<void>;
  deleteAllDbSessions: () => Promise<void>;
  resetDatabase: () => Promise<void>;
  clearSession: (sessionId?: string) => Promise<void>;
}

function reportExport(successKey: string, incompleteFlows = 0) {
  if (incompleteFlows > 0) {
    notify.warning(i18next.t("session.export_incomplete", { count: incompleteFlows }));
  } else {
    notify.success(i18next.t(successKey));
  }
}

let switchGeneration = 0;
let refresh: { port: number; repeat: boolean; promise: Promise<void> } | null = null;

export const useSessionStore = create<SessionStore>((set, get) => ({
  currentSession: null,
  loading: false,
  // Database sessions
  dbSessions: [],
  showSessionId: null, // Initially null, will be set to writing session on first fetch
  loadingSessions: false,

  // Readers share an in-flight request. A mutation requires a fresh read
  // after that request, even when several mutations finish together.
  fetchDbSessions: (afterChange = false) => {
    const port = useSettingsStore.getState().config.proxy_port;
    if (refresh?.port === port) {
      if (afterChange) refresh.repeat = true;
      return refresh.promise;
    }
    const task = { port, repeat: false, promise: Promise.resolve() };
    refresh = task;
    task.promise = (async () => {
      if (!get().dbSessions.length) set({ loadingSessions: true });
      do {
        task.repeat = false;
        try {
          const sessions = await readSessionSummaries(port);
          if (task !== refresh || port !== useSettingsStore.getState().config.proxy_port) break;
          if (!task.repeat && JSON.stringify(sessions) !== JSON.stringify(get().dbSessions)) {
            set({ dbSessions: sessions });
          }
        } catch (error) {
          Logger.error("Failed to fetch sessions:", error);
        }
      } while (task === refresh && task.repeat);
      if (task === refresh) {
        refresh = null;
        if (get().loadingSessions) set({ loadingSessions: false });
      }
    })();
    return task.promise;
  },

  // Switch to a different database session (view only, backend continues writing to active session)
  switchDbSession: async (sessionId: string) => {
    const generation = ++switchGeneration;
    const view = useTrafficStore.getState().viewGeneration;
    set({ loading: true });
    try {
      const port = useSettingsStore.getState().config.proxy_port;

      const knownActive = get().dbSessions.some((s) => s.id === sessionId && s.is_active === 1);
      const snapshot = await readSessionWindow(port, sessionId, knownActive);
      if (generation !== switchGeneration || view !== useTrafficStore.getState().viewGeneration)
        return;
      useTrafficStore.getState().clearLocal(true);
      useTrafficStore.getState().addIndices(snapshot.indices);
      set({ showSessionId: sessionId });
      if (snapshot.isLive) resumeLiveWindow(snapshot.indices);
    } catch (error) {
      Logger.error("Failed to switch session:", error);
      if (generation === switchGeneration) notify.error(i18next.t("session.read_failed"));
    } finally {
      if (generation === switchGeneration) set({ loading: false });
    }
  },

  // Delete a database session
  deleteDbSession: async (sessionId: string) => {
    try {
      const port = useSettingsStore.getState().config.proxy_port;
      const response = await tauriFetch(`http://127.0.0.1:${port}/_relay/session/delete`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: sessionId }),
        cache: "no-store",
      });

      if (response.ok) {
        // Switch to nearest session if viewing the deleted one
        if (get().showSessionId === sessionId) {
          const sessions = get().dbSessions;
          const index = sessions.findIndex((s) => s.id === sessionId);
          // Find next, previous, or null session
          const nextSession = sessions[index + 1] || sessions[index - 1] || null;
          if (nextSession) {
            await get().switchDbSession(nextSession.id);
          } else {
            useTrafficStore.getState().clearLocal();
            set({ showSessionId: null });
          }
        }

        // Remove from local list
        set((state) => ({
          dbSessions: state.dbSessions.filter((s) => s.id !== sessionId),
        }));
        await get().fetchDbSessions(true);
      }
    } catch (error) {
      Logger.error("Failed to delete session:", error);
    }
  },

  // Delete all historical sessions
  deleteAllDbSessions: async () => {
    set({ loadingSessions: true });
    try {
      const port = useSettingsStore.getState().config.proxy_port;
      Logger.info("Requesting clearance of all historical sessions...");
      const response = await tauriFetch(`http://127.0.0.1:${port}/_relay/sessions/delete_all`, {
        method: "POST",
        cache: "no-store",
      });

      if (response.ok) {
        const data = await response.json();
        Logger.info(`All historical sessions cleared. Count: ${data.count || 0}`);

        // Refresh session list
        await get().fetchDbSessions(true);

        // Switch to active session or ensure selection
        const sessions = get().dbSessions;
        const currentShowId = get().showSessionId;
        const stillExists = sessions.some((s) => s.id === currentShowId);

        if (!stillExists && sessions.length > 0) {
          // Find the active session, or just the first one
          const activeSession = sessions.find((s) => s.is_active === 1) || sessions[0];
          // Clear and re-poll traffic store
          await get().switchDbSession(activeSession.id);
        } else if (sessions.length === 0) {
          set({ showSessionId: null });
          useTrafficStore.getState().clearLocal();
        }

        // We can't use the hook here, so we'll import i18next directly
        notify.success(i18next.t("session.all_cleared"));
      } else {
        const errorText = await response.text();
        throw new Error(`Server returned ${response.status}: ${errorText}`);
      }
    } catch (error) {
      Logger.error("Failed to clear historical sessions:", error);
      notify.error(i18next.t("session.clear_error"));
    } finally {
      set({ loadingSessions: false });
    }
  },

  // Reset entire database: clear active session + delete all historical sessions + vacuum
  resetDatabase: async () => {
    set({ loadingSessions: true });
    try {
      const port = useSettingsStore.getState().config.proxy_port;
      Logger.info("Resetting entire database...");
      const response = await tauriFetch(`http://127.0.0.1:${port}/_relay/database/reset`, {
        method: "POST",
        cache: "no-store",
      });

      if (response.ok) {
        const data = await response.json();
        Logger.info(
          `Database reset: cleared ${data.cleared_active_flows || 0} active flows, ` +
            `deleted ${data.deleted_sessions || 0} sessions`,
        );

        // Clear frontend state
        useTrafficStore.getState().clearLocal();
        set({ showSessionId: null });

        // Refresh session list
        await get().fetchDbSessions(true);

        notify.success(i18next.t("database.reset_success"));
      } else {
        const errorText = await response.text();
        throw new Error(`Server returned ${response.status}: ${errorText}`);
      }
    } catch (error) {
      Logger.error("Failed to reset database:", error);
      notify.error(i18next.t("database.reset_error"));
    } finally {
      set({ loadingSessions: false });
    }
  },

  saveSession: async (name, description) => {
    set({ loading: true });
    try {
      // Ask for file path
      const path = await save({
        filters: [
          {
            name: "RelayCraft Session",
            extensions: ["relay"],
          },
        ],
        defaultPath: `${name}.relay`,
      });

      if (!path) {
        set({ loading: false });
        return;
      }

      // Calculate metadata from indices
      const indices = useTrafficStore.getState().indices;
      const metadata: SessionMetadata = {
        createdAt: Date.now(),
        duration:
          indices.length > 0
            ? new Date(indices[indices.length - 1].startedDateTime).getTime() -
              new Date(indices[0].startedDateTime).getTime()
            : 0,
        flowCount: indices.length,
        sizeBytes: indices.reduce((acc, idx) => acc + (idx.size || 0), 0),
        clientInfo: navigator.userAgent,
      };

      // Send metadata to backend to write file
      const port = useSettingsStore.getState().config.proxy_port;
      const sessionId = get().showSessionId;
      const url = new URL(`http://127.0.0.1:${port}/_relay/export_session`);
      url.searchParams.append("path", path); // fetch handles encoding
      if (sessionId) {
        url.searchParams.append("session_id", sessionId);
      }

      const response = await tauriFetch(url.toString(), {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          id: crypto.randomUUID(),
          name,
          description,
          metadata,
        }),
        cache: "no-store",
      });

      if (!response.ok) {
        throw new Error("Failed to export session from backend");
      }

      const result = await response.json();
      if (!result.success) {
        throw new Error("Export failed");
      }

      // Update current session
      const session: Session = {
        id: crypto.randomUUID(),
        name,
        description,
        metadata,
        flows: [], // Flows are not in memory
      };
      set({ currentSession: session });

      reportExport("session.save.success", result.incompleteFlows);
    } catch (error) {
      Logger.error("Failed to save session:", error);
      notify.error(i18next.t("session.export_failed"));
    } finally {
      set({ loading: false });
    }
  },

  loadSession: async () => {
    set({ loading: true });
    try {
      const path = await open({
        filters: [
          {
            name: "RelayCraft Session",
            extensions: ["relay"],
          },
        ],
        multiple: false,
      });

      if (path && typeof path === "string") {
        Logger.info(`Loading session from: ${path}`);

        // Send the file PATH to Python — Python reads the file directly.
        const port = useSettingsStore.getState().config.proxy_port;
        const response = await tauriFetch(`http://127.0.0.1:${port}/_relay/import_session_file`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path }),
          cache: "no-store",
        });

        Logger.info(`Import session file response: ${response.status}`);

        if (response.ok) {
          const data = await response.json();
          const { session_id, status } = data;

          Logger.info(`Session imported started: session_id=${session_id}, status=${status}`);

          useTrafficStore.getState().clearLocal(true);

          if (session_id) {
            set({ showSessionId: session_id });
            await get().fetchDbSessions(true);

            startImportPolling(
              useSessionStore.getState,
              session_id,
              i18next.t("session.import_complete"),
              i18next.t("session.import_failed"),
            );
          }

          notify.success(i18next.t("session.import_started"));
        } else {
          const errorText = await response.text();
          Logger.error(`Session import failed: ${response.status} - ${errorText}`);
        }
      }
    } catch (error) {
      Logger.error("Failed to load session:", error);
    } finally {
      set({ loading: false });
    }
  },

  exportHar: async () => {
    set({ loading: true });
    try {
      // Generate filename with timestamp
      const now = new Date();
      const year = now.getFullYear();
      const month = String(now.getMonth() + 1).padStart(2, "0");
      const day = String(now.getDate()).padStart(2, "0");
      const hours = String(now.getHours()).padStart(2, "0");
      const minutes = String(now.getMinutes()).padStart(2, "0");
      const seconds = String(now.getSeconds()).padStart(2, "0");
      const defaultFilename = `har-${year}-${month}-${day}-${hours}-${minutes}-${seconds}.har`;

      // Ask user for file path first
      const path = await save({
        filters: [
          {
            name: "HTTP Archive",
            extensions: ["har"],
          },
        ],
        defaultPath: defaultFilename,
      });

      if (!path) {
        set({ loading: false });
        return;
      }

      // Request backend to export HAR to file
      const port = useSettingsStore.getState().config.proxy_port;
      const sessionId = get().showSessionId;
      const url = new URL(`http://127.0.0.1:${port}/_relay/export_har`);
      url.searchParams.append("path", path);
      if (sessionId) {
        url.searchParams.append("session_id", sessionId);
      }

      const response = await tauriFetch(url.toString(), {
        cache: "no-store",
      });

      if (!response.ok) {
        throw new Error("Failed to export HAR from backend");
      }

      const result = await response.json();
      if (!result.success) {
        throw new Error("Export failed");
      }

      reportExport("session.export_har_success", result.incompleteFlows);
    } catch (error) {
      Logger.error("Failed to export HAR:", error);
      notify.error(i18next.t("session.export_failed"));
    } finally {
      set({ loading: false });
    }
  },

  importHar: async () => {
    set({ loading: true });
    try {
      const path = await open({
        filters: [
          {
            name: "HTTP Archive",
            extensions: ["har"],
          },
        ],
        multiple: false,
      });

      if (path && typeof path === "string") {
        Logger.info(`Importing HAR from: ${path}`);

        // Send the file PATH to Python — Python reads and parses the file directly.
        // Previously: readTextFile → JSON.parse → JSON.stringify → POST (3× memory).
        const port = useSettingsStore.getState().config.proxy_port;
        const response = await tauriFetch(`http://127.0.0.1:${port}/_relay/import_har_file`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path }),
          cache: "no-store",
        });

        Logger.info(`HAR import file response status: ${response.status}`);

        if (response.ok) {
          const data = await response.json();
          const { session_id, status } = data;

          Logger.info(`HAR import started: session_id=${session_id}, status=${status}`);

          useTrafficStore.getState().clearLocal(true);

          if (session_id) {
            set({ showSessionId: session_id });
            await get().fetchDbSessions(true);
            Logger.info(`Imported HAR into new session: ${session_id}`);

            startImportPolling(
              useSessionStore.getState,
              session_id,
              i18next.t("session.import_har_success"),
              i18next.t("session.import_har_failed"),
            );
          }

          notify.success(i18next.t("session.import_har_started"));
        } else {
          const errorText = await response.text();
          Logger.error(`HAR import failed: ${response.status} - ${errorText}`);
        }
      }
    } catch (error) {
      Logger.error("Failed to import HAR:", error);
    } finally {
      set({ loading: false });
    }
  },

  clearSession: async (sessionId?: string) => {
    const targetId = sessionId || get().showSessionId;
    if (!targetId) return;

    const { dbSessions } = get();
    const sessionToClear = dbSessions.find((s) => s.id === targetId);
    const isHistorical = sessionToClear && sessionToClear.is_active === 0;

    // Historical clearing must leave live breakpoints accessible.
    useTrafficStore.getState().clearLocal(isHistorical);

    // Clear backend database
    const port = useSettingsStore.getState().config.proxy_port;
    try {
      const response = await tauriFetch(`http://127.0.0.1:${port}/_relay/session/clear`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: targetId }),
        cache: "no-store",
      });

      if (response.ok && isHistorical) {
        await get().deleteDbSession(targetId);
      } else {
        await get().fetchDbSessions(true);
      }
    } catch (err) {
      Logger.error("Failed to clear backend session:", err);
    }
  },

  closeSession: () => {
    set({ currentSession: null });
    get().clearSession();
  },
}));
