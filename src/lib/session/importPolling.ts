import { notify } from "../notify";

export interface ImportPollingSessionState {
  fetchDbSessions: () => Promise<void>;
  dbSessions: Array<{ id: string; metadata?: { status?: string; error_message?: string } }>;
  showSessionId: string | null;
  loading: boolean;
  switchDbSession: (sessionId: string) => Promise<void>;
}

/** Refresh only the visible import, without overlapping slow list requests. */
export function startImportPolling(
  getState: () => ImportPollingSessionState,
  sessionId: string,
  successMessage: string,
  errorMessage: string,
): () => void {
  let pollCount = 0;
  let stopped = false;
  let checking = false;
  const stop = () => {
    stopped = true;
    clearInterval(interval);
  };

  const interval = setInterval(async () => {
    if (checking || stopped) return;
    checking = true;
    try {
      await getState().fetchDbSessions();
      if (stopped) return;
      const { dbSessions, showSessionId, loading, switchDbSession } = getState();
      const session = dbSessions.find((s) => s.id === sessionId);
      const status = session?.metadata?.status;
      const finished = status === "ready" || status === "error";
      if (!session || finished || ++pollCount >= 600) stop();
      if (session && !loading && showSessionId === sessionId && (finished || pollCount % 3 === 0)) {
        await switchDbSession(sessionId);
      }
      if (status === "ready") notify.success(successMessage);
      if (status === "error") notify.error(errorMessage);
    } finally {
      checking = false;
    }
  }, 1000);

  return stop;
}
