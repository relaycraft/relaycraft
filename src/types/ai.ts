import type { TFunction } from "i18next";

// i18next 27 overloads `t` with a required options tuple, so a handwritten
// `(key, options?) => string` is no longer a valid target for `useTranslation().t`.
export type TranslateFn = TFunction;

export type AIContextBudgetProfile =
  | "default"
  | "command_center"
  | "rule_assistant"
  | "script_assistant"
  | "store_snapshot";

export interface AIContextOptions {
  includeLogs?: boolean;
  includeHeaders?: boolean;
  includeBody?: boolean;
  maxTrafficCount?: number;
  maxChars?: number;
  budgetProfile?: AIContextBudgetProfile;
}

export interface AIContext {
  /**
   * Concise natural language summary of the system state.
   */
  summary: string;

  /**
   * Compact list of active rules for AI reference.
   */
  activeRules: {
    id: string;
    name: string;
    type: string;
    match: string;
    actionSummary: string;
  }[];

  /**
   * Names of enabled scripts.
   */
  activeScripts: string[];

  /**
   * System configuration snapshot.
   */
  system: {
    proxyPort: number;
    upstreamProxy?: string;
    version: string;
  };

  /**
   * Focus item: Detailed snapshot of the currently selected flow or rule.
   */
  selectedItem?: {
    type: "flow" | "rule";
    id: string;
    details: any; // Simplified for LLM consumption
  };

  /**
   * Enrichment: Recent traffic snapshots (Title/URL only by default).
   */
  recentTraffic?: {
    id: string;
    method: string;
    url: string;
    status?: number;
  }[];

  /**
   * Global traffic overview computed from full in-memory indices.
   * Use this for aggregate questions (counts/rankings/distribution),
   * not `recentTraffic` sample.
   */
  trafficOverview?: {
    totalRequests: number;
    errorCount: number;
    errorRate: number;
    statusDistribution: Record<string, number>;
    topDomains: {
      domain: string;
      count: number;
      errorCount: number;
    }[];
    recentTrafficSampleSize: number;
  };

  /**
   * Enrichment: Recent system/plugin logs.
   */
  recentLogs?: string[];

  /**
   * Active UI state.
   */
  activeTab?: string;

  /**
   * Recent MCP (AI Debugging) activities summary.
   */
  mcpActivitySummary?: {
    action: string;
    status: string;
    intent?: string;
    relatedFlowId?: string;
    relatedRuleId?: string;
  }[];

  /**
   * Lightweight fingerprint for cache/reuse decisions.
   */
  contextHash?: string;
}

export interface AIMessage {
  role: "system" | "user" | "assistant";
  content: string;
}

export interface AIToolMessage {
  role: "system" | "user" | "assistant" | "tool";
  content?: string;
  name?: string;
  tool_call_id?: string;
}

export interface AISettings {
  enabled: boolean;
  provider: string;
  profileId?: string;
  adapterMode?: string;
  apiKey: string;
  customEndpoint?: string;
  model: string;
  maxTokens: number;
  temperature: number;
  enableCaching: boolean;
  maxHistoryMessages: number;
}

export interface AIProfileCapabilities {
  chat: boolean;
  stream: boolean;
  tools: boolean;
}

export interface AIProviderProfile {
  id: string;
  providerId: string;
  label: string;
  adapterMode: string;
  baseUrl: string;
  defaultModel: string;
  supportLevel: string;
  capabilities: AIProfileCapabilities;
}

export interface AICapabilityProbeItem {
  ok: boolean;
  message: string;
}

export interface AICapabilityProbeResult {
  profileId?: string;
  chat: AICapabilityProbeItem;
  stream: AICapabilityProbeItem;
  tools: AICapabilityProbeItem;
}

export interface FunctionParameter {
  type?: "string" | "number" | "boolean" | "object" | "array";
  description?: string;
  enum?: string[];
  properties?: Record<string, FunctionParameter>;
  required?: string[];
  items?: FunctionParameter;
  minimum?: number;
  maximum?: number;
}

export interface FunctionDefinition {
  name: string;
  description: string;
  parameters: {
    type: "object";
    properties: Record<string, FunctionParameter>;
    required?: string[];
  };
}

export interface Tool {
  type: "function";
  function: FunctionDefinition;
}

export type ToolChoice = "auto" | { type: "function"; function: { name: string } };

export interface ToolCall {
  id: string;
  type: "function";
  function: {
    name: string;
    arguments: string;
  };
}

export interface ToolCompletionResult {
  content?: string | null;
  tool_calls?: ToolCall[] | null;
}

export interface StreamingToolCall {
  index: number;
  id?: string;
  function?: {
    name?: string;
    arguments?: string;
  };
}

export interface ChatCompletionChunk {
  choices: {
    delta: {
      content?: string;
      tool_calls?: StreamingToolCall[];
    };
    finish_reason?: string;
  }[];
}

// ── AI usage / privacy statistics (mirrors src-tauri/src/ai/usage.rs) ──────

export interface AiUsageMessage {
  role: string;
  content: string;
  originalChars: number;
  truncated: boolean;
}

export interface AiUsageDailyBucket {
  date: string;
  caller: string;
  model: string;
  requests: number;
  errors: number;
  promptTokens: number;
  completionTokens: number;
  totalTokens: number;
  estimatedRequests: number;
}

export interface AiUsageRecentMeta {
  id: string;
  timestampMs: number;
  caller: string;
  provider: string;
  model: string;
  endpointHost: string;
  stream: boolean;
  tools: boolean;
  toolNames: string[];
  status: string;
  durationMs: number;
  promptTokens: number;
  completionTokens: number;
  totalTokens: number;
  estimated: boolean;
  error: string | null;
  messageCount: number;
  totalChars: number;
}

export interface AiUsageSummary {
  daily: AiUsageDailyBucket[];
  recent: AiUsageRecentMeta[];
}

export interface AiUsageRecord extends AiUsageRecentMeta {
  messages: AiUsageMessage[];
}

export interface AiKeyStatus {
  provider: string;
  hasKey: boolean;
  masked: string;
}
