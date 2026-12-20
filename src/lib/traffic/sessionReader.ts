import { fetch as tauriFetch } from "@tauri-apps/plugin-http";
import i18n from "../../i18n";
import {
  type NotificationPriority,
  type NotificationType,
  useNotificationStore,
} from "../../stores/notificationStore";
import type { DbSession } from "../../stores/sessionStore";
import type { FlowIndex } from "../../types";
import { Logger } from "../logger";

interface EngineNotice {
  title_key: string;
  message_key: string;
  params?: Record<string, string>;
  type?: NotificationType;
  priority?: NotificationPriority;
}

export function forwardNotifications(notices?: EngineNotice[]) {
  for (const n of notices ?? []) {
    try {
      useNotificationStore.getState().addNotification({
        title: i18n.t(n.title_key, n.params ?? {}),
        message: i18n.t(n.message_key, n.params ?? {}),
        type: n.type ?? "info",
        category: "system",
        priority: n.priority ?? "normal",
        source: "database",
      });
    } catch (error) {
      Logger.error("Failed to display engine notification", error);
    }
  }
}

// A snapshot is independent of the live event stream, including its cursor.
export async function readSessionWindow(port: number, sessionId: string, knownActive: boolean) {
  const base = `http://127.0.0.1:${port}/_relay`;
  const params = new URLSearchParams({ session_id: sessionId });
  let response = await tauriFetch(`${base}/session/indices?${params}`, { cache: "no-store" });
  const legacy = [404, 405, 501].includes(response.status);
  if (legacy) {
    response = await tauriFetch(`${base}/poll?${params}&since=0&limit=5000`, { cache: "no-store" });
  }
  if (!response.ok) throw new Error(`Session read failed: ${response.status}`);
  const data = await response.json();
  if (legacy) forwardNotifications(data.notifications);
  if (!Array.isArray(data.indices)) throw new Error("Invalid session window");
  return { indices: data.indices as FlowIndex[], isLive: data.is_active ?? knownActive };
}

export async function readSessionSummaries(port: number): Promise<DbSession[]> {
  const response = await tauriFetch(`http://127.0.0.1:${port}/_relay/sessions`, {
    cache: "no-store",
  });
  if (!response.ok) throw new Error(`Session list failed: ${response.status}`);
  const sessions: DbSession[] = await response.json();
  if (!Array.isArray(sessions)) throw new Error("Invalid session list");
  for (const session of sessions) {
    if (typeof session.metadata === "string") {
      try {
        session.metadata = JSON.parse(session.metadata);
      } catch {
        session.metadata = undefined;
      }
    }
  }
  return sessions;
}
