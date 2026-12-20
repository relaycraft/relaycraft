import {
  AlertTriangle,
  Code,
  Copy,
  Crosshair,
  RotateCcw,
  Send,
  Terminal,
  Workflow,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { generateCurlCommand } from "../../../lib/curl";
import { Logger } from "../../../lib/logger";
import { notify } from "../../../lib/notify";
import { replayRequest } from "../../../lib/traffic";
import { useCaptureScopeStore } from "../../../stores/captureScopeStore";
import { useComposerStore } from "../../../stores/composerStore";
import {
  type TrafficFlowSummary,
  usePluginContextMenuStore,
} from "../../../stores/pluginContextMenuStore";
import { useRuleStore } from "../../../stores/ruleStore";
import { useTrafficStore } from "../../../stores/trafficStore";
import { useUIStore } from "../../../stores/uiStore";
import type { Flow, FlowIndex } from "../../../types";
import { getHeaderValue } from "../../../types";
import type { ContextMenuItem } from "../../common/ContextMenu";

// Type for the modal state callback
export type BreakpointModalState = {
  isOpen: boolean;
  url: string;
  method: string;
};

export function useTrafficContextMenu() {
  const { t } = useTranslation();
  const isMac = useUIStore((state) => state.isMac);
  const setDraftRule = useRuleStore((state) => state.setDraftRule);
  const setActiveTab = useUIStore((state) => state.setActiveTab);
  const selectFlow = useTrafficStore((state) => state.selectFlow);
  const indices = useTrafficStore((state) => state.indices);
  // State for breakpoint modal
  const [breakpointModal, setBreakpointModal] = useState<BreakpointModalState>({
    isOpen: false,
    url: "",
    method: "GET",
  });

  const [menuVisible, setMenuVisible] = useState(false);
  const [menuPosition, setMenuPosition] = useState({ x: 0, y: 0 });
  const [menuTargetIndex, setMenuTargetIndex] = useState<FlowIndex | null>(null);
  const [menuTargetFlow, setMenuTargetFlow] = useState<Flow | null>(null);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);
  const [pausedIndices, setPausedIndices] = useState<FlowIndex[] | null>(null);
  const isStreamingFlow = !!(
    menuTargetIndex?.isWebsocket ||
    menuTargetIndex?.isSse ||
    menuTargetFlow?._rc?.isWebsocket ||
    menuTargetFlow?._rc?.isSse
  );

  const pluginMenuItems = usePluginContextMenuStore((s) => s.items);

  // Open breakpoint modal with the target URL
  const openBreakpointModal = useCallback((url: string, method: string = "GET") => {
    setBreakpointModal({ isOpen: true, url, method });
  }, []);

  const closeBreakpointModal = useCallback(() => {
    setBreakpointModal({ isOpen: false, url: "", method: "GET" });
  }, []);

  const menuGeneration = useRef(0);
  const viewGeneration = useTrafficStore((state) => state.viewGeneration);
  const handleContextMenu = useCallback(
    async (e: React.MouseEvent, index: FlowIndex) => {
      e.preventDefault();
      e.stopPropagation();
      const generation = ++menuGeneration.current;
      setMenuTargetFlow(null);
      setMenuTargetIndex(index);
      setMenuPosition({ x: e.clientX, y: e.clientY });
      setMenuVisible(true);
      setPausedIndices(indices);

      // Load full flow detail on demand
      setIsLoadingDetail(true);
      try {
        const flow = await useTrafficStore.getState().loadDetail(index.id);
        if (generation !== menuGeneration.current) return;
        setMenuTargetFlow(flow);
      } catch (error) {
        Logger.error("Failed to load flow detail for context menu:", error);
        if (generation === menuGeneration.current) setMenuTargetFlow(null);
      } finally {
        if (generation === menuGeneration.current) setIsLoadingDetail(false);
      }
    },
    [indices],
  );

  const handleCloseMenu = useCallback(() => {
    ++menuGeneration.current;
    setIsLoadingDetail(false);
    setMenuVisible(false);
    setPausedIndices(null);
    setMenuTargetFlow(null);
    setMenuTargetIndex(null);
  }, []);

  useEffect(() => {
    if (viewGeneration > 0) handleCloseMenu();
  }, [viewGeneration, handleCloseMenu]);

  // Context menu items - some are disabled until flow detail loads
  const contextMenuItems: ContextMenuItem[] = menuTargetIndex
    ? [
        {
          label: t("traffic.context_menu.copy_url"),
          icon: <Copy className="w-3.5 h-3.5" />,
          shortcut: isMac ? "⌘C" : "Ctrl+C",
          disabled: isLoadingDetail,
          onClick: () => {
            // URL is available in FlowIndex
            navigator.clipboard.writeText(menuTargetIndex.url);
            notify.success(t("traffic.context_menu.url_copied"), {
              toastOnly: true,
            });
          },
        },
        {
          label: t("traffic.context_menu.copy_curl"),
          icon: <Terminal className="w-3.5 h-3.5" />,
          disabled: !menuTargetFlow || !!menuTargetFlow.request._bodyStatus,
          onClick: () => {
            if (menuTargetFlow) {
              navigator.clipboard.writeText(generateCurlCommand(menuTargetFlow));
              notify.success(t("traffic.context_menu.curl_copied"), {
                toastOnly: true,
              });
            }
          },
        },
        { separator: true, label: "" },
        {
          label: t("traffic.context_menu.create_rule"),
          icon: <Workflow className="w-3.5 h-3.5" />,
          disabled: !menuTargetFlow,
          onClick: () => {
            if (!menuTargetFlow) return;
            const { isEditorDirty, selectRule } = useRuleStore.getState();
            const { showConfirm } = useUIStore.getState();

            const createNewRule = () => {
              // Truncate body if too large to prevent UI freeze
              let bodyContent = menuTargetFlow.response.content.text || "";
              if (bodyContent.length > 50000) {
                bodyContent = `${bodyContent.slice(0, 10000)}\n\n[TRUNCATED_FOR_PERFORMANCE: Content > 50KB]`;
                notify.warning(
                  t(
                    "traffic.context_menu.body_truncated",
                    'Body truncated for performance. Use "Map Local" for large files.',
                  ),
                );
              }

              selectRule(null);
              setDraftRule({
                name: `Mock ${new URL(menuTargetFlow.request.url).pathname}`,
                type: "rewrite_body",
                match: {
                  request: [
                    {
                      type: "url",
                      value: menuTargetFlow.request.url,
                      matchType: "exact",
                    },
                    {
                      type: "method",
                      value: menuTargetFlow.request.method,
                      matchType: "equals",
                    },
                  ],
                  response: [],
                },
                actions: [
                  {
                    type: "rewrite_body",
                    target: "response",
                    set: {
                      content: bodyContent,
                      statusCode: menuTargetFlow.response.status,
                      contentType:
                        menuTargetFlow.response.content.mimeType ||
                        getHeaderValue(menuTargetFlow.response.headers, "Content-Type") ||
                        getHeaderValue(menuTargetFlow.response.headers, "content-type"),
                    },
                  },
                ] as any,
              });
              setActiveTab("rules");
              selectFlow(null);
            };

            if (isEditorDirty) {
              showConfirm({
                title: t("rules.alerts.discard_title"),
                message: t("rules.alerts.discard_msg"),
                variant: "warning",
                onConfirm: createNewRule,
              });
            } else {
              createNewRule();
            }
          },
        },
        ...(isStreamingFlow
          ? []
          : [
              { separator: true, label: "" },
              {
                label: t("traffic.context_menu.replay"),
                icon: <RotateCcw className="w-3.5 h-3.5" />,
                shortcut: isMac ? "⌘R" : "Ctrl+R",
                disabled: !menuTargetFlow || !!menuTargetFlow.request._bodyStatus,
                onClick: async () => {
                  if (!menuTargetFlow) return;
                  try {
                    await replayRequest(menuTargetFlow.request);
                    notify.success(t("traffic.replay_success"), { toastOnly: true });
                  } catch (_error) {
                    notify.error(t("traffic.replay_failed"));
                  }
                  handleCloseMenu();
                },
              },
              {
                label: t("traffic.context_menu.edit_composer"),
                icon: <Send className="w-3.5 h-3.5" />,
                shortcut: isMac ? "⌘E" : "Ctrl+E",
                disabled: !menuTargetFlow,
                onClick: () => {
                  if (!menuTargetFlow) return;
                  useComposerStore.getState().setComposerFromFlow(menuTargetFlow);
                  setActiveTab("composer");
                  handleCloseMenu();
                },
              },
            ]),
        { separator: true, label: "" },
        {
          label: t("traffic.context_menu.set_breakpoint"),
          icon: <AlertTriangle className="w-3.5 h-3.5" />,
          onClick: () => {
            openBreakpointModal(menuTargetIndex.url, menuTargetIndex.method);
            handleCloseMenu();
          },
        },
        ...(menuTargetIndex?.processName
          ? [
              {
                label: t("traffic.context_menu.record_only_process", {
                  name: menuTargetIndex.processName,
                }),
                icon: <Crosshair className="w-3.5 h-3.5" />,
                onClick: () => {
                  useCaptureScopeStore
                    .getState()
                    .apply({ include: [menuTargetIndex.processName!], exclude: [] })
                    .then(() =>
                      notify.success(t("capture_scope.applied_toast"), { toastOnly: true }),
                    )
                    .catch((e) =>
                      notify.error(typeof e === "string" ? e : t("capture_scope.apply_failed")),
                    );
                  handleCloseMenu();
                },
              } as ContextMenuItem,
            ]
          : []),
        { separator: true, label: "" },
        {
          label: t("traffic.context_menu.copy_req_body"),
          icon: <Code className="w-3.5 h-3.5" />,
          disabled: !menuTargetFlow?.request.postData?.text,
          onClick: () => {
            if (menuTargetFlow?.request.postData?.text) {
              navigator.clipboard.writeText(menuTargetFlow.request.postData.text);
              notify.success(t("traffic.context_menu.req_body_copied"), {
                toastOnly: true,
              });
            }
          },
        },
        {
          label: t("traffic.context_menu.copy_res_body"),
          icon: <Code className="w-3.5 h-3.5" />,
          disabled: !menuTargetFlow?.response.content.text,
          onClick: () => {
            if (menuTargetFlow?.response.content.text) {
              navigator.clipboard.writeText(menuTargetFlow.response.content.text);
              notify.success(t("traffic.context_menu.res_body_copied"), {
                toastOnly: true,
              });
            }
          },
        },
        // ── Plugin-contributed context menu items ────────────────────────────
        ...(() => {
          if (!menuTargetFlow || pluginMenuItems.length === 0) return [];

          const flowSummary: TrafficFlowSummary = {
            method: menuTargetFlow.request.method,
            url: menuTargetFlow.request.url,
            headers: Object.fromEntries(
              (menuTargetFlow.request.headers ?? []).map((h) => [h.name, h.value]),
            ),
            body: menuTargetFlow.request.postData?.text ?? null,
          };

          const entries: ContextMenuItem[] = pluginMenuItems
            .filter((item) => !item.when || item.when(flowSummary))
            .map((item) => {
              const Icon = item.icon;
              return {
                label: typeof item.label === "function" ? item.label() : item.label,
                icon: Icon ? <Icon className="w-3.5 h-3.5" /> : undefined,
                disabled: false,
                onClick: () => {
                  item.onClick(flowSummary);
                  handleCloseMenu();
                },
              };
            });

          if (entries.length === 0) return [];
          return [{ separator: true, label: "" } as ContextMenuItem, ...entries];
        })(),
      ]
    : [];

  return {
    menuVisible,
    menuPosition,
    contextMenuItems,
    handleContextMenu,
    handleCloseMenu,
    pausedIndices,
    // Breakpoint modal state
    breakpointModal,
    openBreakpointModal,
    closeBreakpointModal,
  };
}
