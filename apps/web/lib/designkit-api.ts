import { STATUS_LABELS, type DesignKitCapability, type DesignKitSuiteStatus } from "@creation-engine/contracts";

import { DEFAULT_API_BASE, requestJson } from "./agent-api";

export const designKitPlatforms = {
  taobao: "淘宝", pinduoduo: "拼多多", tiktok_shop: "TikTok Shop", amazon: "亚马逊", temu: "Temu",
};

export const designKitMarkets = { CN: "中国", US: "美国", JP: "日本", ES: "西班牙", RU: "俄罗斯" };
export const designKitLanguages = {
  Chinese: "简体中文", English: "英语", Japanese: "日语", Spanish: "西班牙语", Russian: "俄语",
};
export const designKitRatios = ["1:1", "3:4", "9:16", "16:9"] as const;

export interface DesignKitOptions {
  description: string;
  platform: keyof typeof designKitPlatforms;
  market: keyof typeof designKitMarkets;
  language: keyof typeof designKitLanguages;
  aspectRatio: typeof designKitRatios[number];
}

export interface DesignKitItem {
  id: string;
  label: string;
  opaqueName: string;
  adopted: boolean;
}

export interface DesignKitSuite {
  id: string;
  batchId: string | null;
  status: DesignKitSuiteStatus;
  total: number;
  options: DesignKitOptions;
  message: string | null;
  createdAt: string;
  items: DesignKitItem[];
}

function parseSuite(value: unknown): DesignKitSuite {
  if (!value || typeof value !== "object" || !("status" in value) || typeof value.status !== "string"
    || !Object.prototype.hasOwnProperty.call(STATUS_LABELS.designKit, value.status)) {
    throw new Error("服务返回了无法识别的套图状态，请刷新后重试。");
  }
  return value as DesignKitSuite;
}

function parseSuites(value: unknown): DesignKitSuite[] {
  if (!Array.isArray(value)) throw new Error("服务返回了无法识别的套图列表，请刷新后重试。");
  return value.map(parseSuite);
}

function parseCapability(value: unknown): DesignKitCapability {
  if (!value || typeof value !== "object" || !("configured" in value) || typeof value.configured !== "boolean") {
    throw new Error("服务返回了无法识别的美图配置状态，请刷新后重试。");
  }
  const tokenSource = "tokenSource" in value ? value.tokenSource : null;
  if (tokenSource !== null && tokenSource !== "runtime" && tokenSource !== "environment") {
    throw new Error("服务返回了无法识别的美图配置来源，请刷新后重试。");
  }
  return { configured: value.configured, tokenSource };
}

function request<T>(path: string, init?: RequestInit, parse: (value: unknown) => T = (value) => value as T) {
  const baseUrl = typeof window === "undefined" ? process.env.API_BASE_URL ?? DEFAULT_API_BASE : DEFAULT_API_BASE;
  return requestJson("/api/v1/designkit" + path, init ?? { cache: "no-store" }, parse,
    fetch, baseUrl);
}

function jsonRequest(method: string, body: object): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export const designKitApi = {
  capability: () => request("/capability", undefined, parseCapability),
  setToken: (token: string) => request("/token", jsonRequest("POST", { token }), parseCapability),
  list: () => request("/suites", undefined, parseSuites),
  load: (id: string) => request(`/suites/${encodeURIComponent(id)}`, undefined, parseSuite),
  submit: (options: DesignKitOptions, image: File, requestId: string) => {
    const body = new FormData();
    for (const [key, value] of Object.entries(options)) body.set(key, value);
    body.set("file", image);
    body.set("requestId", requestId);
    return request("/suites", { method: "POST", body }, parseSuite);
  },
  refresh: (id: string) => request(`/suites/${encodeURIComponent(id)}/refresh`, { method: "POST" }, parseSuite),
  adopt: (id: string, itemId: string, adopted: boolean) => request(
    `/suites/${encodeURIComponent(id)}/items/${encodeURIComponent(itemId)}/adoption`,
    jsonRequest("PUT", { adopted }),
    parseSuite,
  ),
  loadItem: (id: string, itemId: string) => request<DesignKitItem & { width: number; height: number }>(
    `/suites/${encodeURIComponent(id)}/items/${encodeURIComponent(itemId)}`,
  ),
};
