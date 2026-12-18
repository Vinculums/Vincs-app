import {
  createVincCorpusSupplement,
  hubConnection,
  type MemoryCorpusSupplement,
} from "./supplement.ts";
import {
  TOOL_NAMES,
  createVincMemoryCapability,
  createVincMemoryTools,
  type PluginTool,
  type VincMemoryCapability,
} from "./memory.ts";

export type VincPluginApi = {
  config?: unknown;
  pluginConfig?: unknown;
  logger?: { warn(msg: string): void };
  registerMemoryCorpusSupplement(supplement: MemoryCorpusSupplement): void;
  registerMemoryCapability?(capability: VincMemoryCapability): void;
  registerTool?(factory: (ctx: unknown) => PluginTool[] | null, opts?: { names?: string[] }): void;
};

type VincPluginConfig = {
  url?: string;
  apiKey?: string;
  maxResults?: number;
  timeoutMs?: number;
  agents?: string[];
};

export const DEFAULT_HUB_URL = "https://mcp.vincs.io/mcp";
export const PLUGIN_ID = "vinc";

export function ownsMemorySlot(config: unknown): boolean {
  const slots = (config as { plugins?: { slots?: { memory?: unknown } } } | undefined)?.plugins?.slots;
  return slots?.memory === PLUGIN_ID;
}

function agentOf(ctx: unknown): string | undefined {
  const id = (ctx as { agentId?: unknown } | null | undefined)?.agentId;
  return typeof id === "string" ? id : undefined;
}

export function register(api: VincPluginApi): void {
  const cfg = (api.pluginConfig ?? {}) as VincPluginConfig;
  const apiKey = cfg.apiKey ?? process.env.VINC_REMOTE_MCP_TOKEN ?? "";
  if (!apiKey) {
    api.logger?.warn(
      "vinc: apiKey 미설정이라 등록하지 않는다 " +
        "(plugins.entries.vinc.config.apiKey 에 읽기 전용 키 vinc_ro_ 를 넣을 것)",
    );
    return;
  }
  const options = {
    url: cfg.url ?? DEFAULT_HUB_URL,
    apiKey,
    maxResults: cfg.maxResults,
    timeoutMs: cfg.timeoutMs,
    log: api.logger,
  };
  api.registerMemoryCorpusSupplement(createVincCorpusSupplement(options));
  if (!ownsMemorySlot(api.config)) return;
  const hub = hubConnection(options);
  api.registerMemoryCapability?.(createVincMemoryCapability(hub, options));
  const agents = Array.isArray(cfg.agents) ? cfg.agents.filter((a) => typeof a === "string") : [];
  if (!agents.length) {
    api.logger?.warn("vinc: config.agents 가 비어 memory_search / memory_get 도구를 어느 에이전트에도 내주지 않는다");
  }
  api.registerTool?.(
    (ctx) => {
      const agent = agentOf(ctx);
      return agent && agents.includes(agent) ? createVincMemoryTools(hub, options) : null;
    },
    { names: [...TOOL_NAMES] },
  );
}

export default {
  id: PLUGIN_ID,
  name: "Vinc",
  description:
    "Vinc account graph as OpenClaw memory: the memory slot and a corpus supplement, both read only.",
  register,
};
