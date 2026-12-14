import type {
  AgentAsset,
  AgentCapability,
  AgentGeneration,
  AgentGenerationTarget,
  AgentMessage,
  AgentSession,
  AgentSessionDetail,
  AgentToolCall,
  AgentTurnResponse,
  GenerationStatus,
  GenerationAttempt,
  EditRequirement,
  PreservationCheck,
  QualityDefect,
  QualityReview,
  RequestBrief,
  RequirementCheck,
  QualitySource,
  QualityStatus,
  DesignDocument,
  DesignLayer,
} from "@creation-engine/contracts";
import {
  GENERATION_STATUSES, PRESERVATION_STATUSES, QUALITY_SEVERITIES, QUALITY_SOURCES, QUALITY_STATUSES,
  QUALITY_VERDICTS, REQUIREMENT_STATUSES,
} from "@creation-engine/contracts";


export type AgentFetcher = (input: string, init?: RequestInit) => Promise<Response>;

export const DEFAULT_API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";
const generationStatuses = new Set<string>(GENERATION_STATUSES);
const MESSAGE_ROLES = new Set(["USER", "ASSISTANT", "TOOL"]);
const ASPECT_RATIOS = new Set(["1:1", "3:4", "4:3", "16:9", "9:16"]);
const qualityStatuses = new Set<string>(QUALITY_STATUSES);
const qualityVerdicts = new Set<string>(QUALITY_VERDICTS);
const QUALITY_CODES = new Set(["PRODUCT_STRUCTURE", "HAND_ANATOMY", "HUMAN_ANATOMY", "TEXT_LOGO", "COLOR_MATERIAL", "COMPOSITION", "ARTIFACT", "WATERMARK"]);
const qualitySeverities = new Set<string>(QUALITY_SEVERITIES);
const REQUIREMENT_CATEGORIES = new Set(["TEXTURE_DETAIL", "SCENE_COLOR", "COMPOSITION_LAYOUT", "DETAIL_CLEANUP", "OTHER"]);
const requirementStatuses = new Set<string>(REQUIREMENT_STATUSES);
const PRESERVATION_CODES = new Set(["PRODUCT_STRUCTURE", "TEXT_LOGO", "COLOR_MATERIAL", "UNREQUESTED_CHANGE"]);
const preservationStatuses = new Set<string>(PRESERVATION_STATUSES);
const ATTEMPT_STATUSES = new Set(["RUNNING", "COMPLETED", "FAILED"]);

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) invalid();
  return value as Record<string, unknown>;
}

function string(value: unknown): string {
  if (typeof value !== "string") invalid();
  return value;
}

function nonEmptyString(value: unknown): string {
  const parsed = string(value);
  if (!parsed.trim()) invalid();
  return parsed;
}

function number(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value)) invalid();
  return value;
}

function boolean(value: unknown): boolean {
  if (typeof value !== "boolean") invalid();
  return value;
}

function nullableString(value: unknown): string | null {
  return value === null || value === undefined ? null : string(value);
}

function nullableNumber(value: unknown): number | null {
  return value === null || value === undefined ? null : number(value);
}

function array<T>(value: unknown, parser: (item: unknown) => T): T[] {
  if (!Array.isArray(value)) invalid();
  return value.map(parser);
}

function invalid(): never {
  throw new Error("服务返回了无法识别的数据，请刷新后重试。");
}

function parseSession(value: unknown): AgentSession {
  const item = object(value);
  return {
    id: string(item.id),
    title: string(item.title),
    createdAt: string(item.createdAt),
    updatedAt: string(item.updatedAt),
  };
}

function parseMessage(value: unknown): AgentMessage {
  const item = object(value);
  const role = string(item.role);
  if (!MESSAGE_ROLES.has(role)) invalid();
  return {
    id: string(item.id),
    sessionId: string(item.sessionId),
    role: role as AgentMessage["role"],
    content: string(item.content),
    clientRequestId: nullableString(item.clientRequestId),
    skillVersion: nullableString(item.skillVersion),
    createdAt: string(item.createdAt),
  };
}

function parseAsset(value: unknown): AgentAsset {
  const item = object(value);
  const kind = string(item.kind);
  if (kind !== "UPLOAD" && kind !== "GENERATION") invalid();
  return {
    id: string(item.id),
    sessionId: string(item.sessionId),
    kind,
    mediaType: string(item.mediaType),
    originalName: nullableString(item.originalName),
    opaqueName: string(item.opaqueName),
    sizeBytes: number(item.sizeBytes),
    createdAt: string(item.createdAt),
  };
}

function parseToolCall(value: unknown): AgentToolCall {
  const item = object(value);
  const status = string(item.status);
  if (!new Set(["PENDING", "COMPLETED", "FAILED", "REJECTED"]).has(status)) invalid();
  return {
    id: string(item.id),
    sessionId: string(item.sessionId),
    messageId: string(item.messageId),
    toolName: string(item.toolName),
    arguments: object(item.arguments),
    result: item.result === null || item.result === undefined ? null : object(item.result),
    status: status as AgentToolCall["status"],
    createdAt: string(item.createdAt),
    completedAt: nullableString(item.completedAt),
  };
}

function parseQualityDefect(value: unknown): QualityDefect {
  const item = object(value);
  const code = string(item.code);
  const severity = string(item.severity);
  if (!QUALITY_CODES.has(code) || !qualitySeverities.has(severity)) invalid();
  return {
    code: code as QualityDefect["code"],
    severity: severity as QualityDefect["severity"],
    region: string(item.region),
    evidence: string(item.evidence),
    repairInstruction: string(item.repairInstruction),
  };
}

function parseRequirement(value: unknown): EditRequirement {
  const item = object(value);
  const category = string(item.category);
  if (!REQUIREMENT_CATEGORIES.has(category)) invalid();
  return {
    id: nonEmptyString(item.id),
    category: category as EditRequirement["category"],
    label: nonEmptyString(item.label),
    instruction: nonEmptyString(item.instruction),
    acceptanceCriteria: nonEmptyString(item.acceptanceCriteria),
  };
}

function parseRequestBrief(value: unknown): RequestBrief {
  const item = object(value);
  const aspectRatio = string(item.aspectRatio);
  if (!ASPECT_RATIOS.has(aspectRatio)) invalid();
  const requiredChanges = array(item.requiredChanges, parseRequirement);
  if (requiredChanges.length < 1 || requiredChanges.length > 12) invalid();
  const ids = requiredChanges.map((entry) => entry.id);
  if (new Set(ids).size !== ids.length) invalid();
  const preserveRules = array(item.preserveRules, nonEmptyString);
  const forbiddenChanges = array(item.forbiddenChanges, nonEmptyString);
  if (!preserveRules.length || !forbiddenChanges.length) invalid();
  return {
    ...(item.styleReferenceAssetId === undefined ? {} : { styleReferenceAssetId: nonEmptyString(item.styleReferenceAssetId) }),
    requiredChanges,
    preserveRules,
    forbiddenChanges,
    aspectRatio: aspectRatio as RequestBrief["aspectRatio"],
  };
}

function parseRequirementCheck(value: unknown): RequirementCheck {
  const item = object(value);
  const status = string(item.status);
  if (!requirementStatuses.has(status)) invalid();
  return {
    requirementId: nonEmptyString(item.requirementId),
    status: status as RequirementCheck["status"],
    evidence: nonEmptyString(item.evidence),
  };
}

function parsePreservationCheck(value: unknown): PreservationCheck {
  const item = object(value);
  const code = string(item.code);
  const status = string(item.status);
  if (!PRESERVATION_CODES.has(code) || !preservationStatuses.has(status)) invalid();
  return {
    code: code as PreservationCheck["code"],
    status: status as PreservationCheck["status"],
    evidence: nonEmptyString(item.evidence),
  };
}

function parseQualityReview(value: unknown): QualityReview {
  const item = object(value);
  const verdict = string(item.verdict);
  if (!qualityVerdicts.has(verdict)) invalid();
  const score = nullableNumber(item.score);
  const attemptNumber = item.attemptNumber === undefined || item.attemptNumber === null
    ? null
    : number(item.attemptNumber);
  if (score !== null && (!Number.isInteger(score) || score < 0 || score > 100)) invalid();
  if (attemptNumber !== null && attemptNumber !== 1 && attemptNumber !== 2) invalid();
  return {
    id: string(item.id),
    attemptId: nullableString(item.attemptId),
    attemptNumber: attemptNumber as 1 | 2 | null,
    verdict: verdict as QualityReview["verdict"],
    score,
    requirementChecks: item.requirementChecks === undefined
      ? []
      : array(item.requirementChecks, parseRequirementCheck),
    preservationChecks: item.preservationChecks === undefined
      ? []
      : array(item.preservationChecks, parsePreservationCheck),
    defects: array(item.defects, parseQualityDefect),
    summary: string(item.summary),
    reviewerRequestId: nullableString(item.reviewerRequestId),
    createdAt: string(item.createdAt),
  };
}

function validateReviewEvidence(review: QualityReview, brief: RequestBrief): void {
  if (review.verdict === "ERROR") return;
  const expectedIds = brief.requiredChanges.map((item) => item.id);
  const actualIds = review.requirementChecks.map((item) => item.requirementId);
  if (actualIds.length !== expectedIds.length
    || new Set(actualIds).size !== actualIds.length
    || expectedIds.some((id) => !actualIds.includes(id))) invalid();
  const codes = review.preservationChecks.map((item) => item.code);
  if (codes.length !== PRESERVATION_CODES.size
    || new Set(codes).size !== codes.length
    || [...PRESERVATION_CODES].some((code) => !codes.includes(code as PreservationCheck["code"]))) invalid();
  const gatePassed = review.score !== null
    && review.score >= 85
    && review.requirementChecks.every((item) => item.status === "PASS")
    && review.preservationChecks.every((item) => item.status === "PASS")
    && review.defects.every((item) => item.severity !== "CRITICAL");
  if ((review.verdict === "PASSED") !== gatePassed) invalid();
}

function parseAttempt(value: unknown): GenerationAttempt {
  const item = object(value);
  const attemptNumber = number(item.attemptNumber);
  const status = string(item.status);
  if ((attemptNumber !== 1 && attemptNumber !== 2) || !ATTEMPT_STATUSES.has(status)) invalid();
  return {
    id: string(item.id),
    attemptNumber: attemptNumber as 1 | 2,
    inputAssetId: string(item.inputAssetId),
    outputAssetId: nullableString(item.outputAssetId),
    prompt: string(item.prompt),
    providerRequestId: nullableString(item.providerRequestId),
    status: status as GenerationAttempt["status"],
    createdAt: string(item.createdAt),
    completedAt: nullableString(item.completedAt),
  };
}

function parseDesign(value: unknown, id: string): DesignDocument {
  const item = object(value);
  const size = (input: unknown) => {
    const parsed = number(input);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 8192) invalid();
    return parsed;
  };
  const colorValue = (input: unknown) => {
    const parsed = string(input);
    if (!/^#[0-9a-f]{6}$/i.test(parsed)) invalid();
    return parsed;
  };
  const nonNegative = (input: unknown) => {
    const parsed = number(input);
    if (parsed < 0) invalid();
    return parsed;
  };
  if (item.id !== id || item.reviewStatus !== "DRAFT") invalid();
  const layers = array(item.layers, (input): DesignLayer => {
    const layer = object(input);
    const type = string(layer.type);
    if (type !== "image" && type !== "text" && type !== "background") invalid();
    const sourceUrl = nullableString(layer.sourceUrl) ?? undefined;
    if (type === "image" && !/^\/editor-media\/[a-f0-9]{32}\.(?:png|jpg|webp)$/i.test(sourceUrl ?? "")) invalid();
    const color = nullableString(layer.color) ?? undefined;
    if (color && !/^#[0-9a-f]{6}$/i.test(color)) invalid();
    if (layer.shape !== undefined && layer.shape !== "ellipse") invalid();
    const border = layer.border === undefined ? undefined : object(layer.border);
    const shadow = layer.shadow === undefined ? undefined : object(layer.shadow);
    const fontWeight = layer.fontWeight === undefined ? undefined : number(layer.fontWeight);
    if (fontWeight !== undefined && (!Number.isInteger(fontWeight) || fontWeight < 1 || fontWeight > 1000)) invalid();
    return {
      id: nonEmptyString(layer.id), name: nonEmptyString(layer.name), type,
      visible: boolean(layer.visible), locked: boolean(layer.locked), x: number(layer.x),
      y: number(layer.y), width: size(layer.width), height: size(layer.height), opacity: number(layer.opacity),
      sourceUrl, color, shape: layer.shape, content: nullableString(layer.content) ?? undefined,
      fontSize: layer.fontSize === undefined ? undefined : size(layer.fontSize),
      fontWeight,
      rotation: layer.rotation === undefined ? undefined : number(layer.rotation),
      border: border && { width: nonNegative(border.width), color: colorValue(border.color) },
      shadow: shadow && { blur: nonNegative(shadow.blur), offsetX: number(shadow.offsetX),
        offsetY: number(shadow.offsetY), color: colorValue(shadow.color) },
    };
  });
  if (!layers.length || layers.length > 30 || new Set(layers.map((layer) => layer.id)).size !== layers.length) invalid();
  const measured = object(item.measurements);
  return {
    id, title: nonEmptyString(item.title), width: size(item.width), height: size(item.height),
    version: size(item.version), reviewStatus: "DRAFT", layers,
    measurements: {
      product_percent: number(measured.product_percent),
      footer_percent: number(measured.footer_percent),
      product_footer_gap_px: number(measured.product_footer_gap_px),
    },
  };
}

function parseGeneration(value: unknown): AgentGeneration {
  const item = object(value);
  const status = string(item.status);
  const aspectRatio = string(item.aspectRatio);
  const qualityStatus = item.qualityStatus === undefined
    ? "UNREVIEWED"
    : string(item.qualityStatus);
  const qualitySource = item.qualitySource === undefined ? "LEGACY" : string(item.qualitySource);
  if (!QUALITY_SOURCES.some((source) => source === qualitySource)) invalid();
  const deliverable = item.qualitySource !== undefined && item.deliverable !== undefined
    ? boolean(item.deliverable)
    : false;
  const attemptCount = item.attemptCount === undefined ? 0 : number(item.attemptCount);
  if (!generationStatuses.has(status) || !ASPECT_RATIOS.has(aspectRatio)) invalid();
  if (!qualityStatuses.has(qualityStatus)
    || !Number.isInteger(attemptCount) || attemptCount < 0 || attemptCount > 2) invalid();
  const rootSourceAssetId = nullableString(item.rootSourceAssetId);
  const requestBrief = item.requestBrief === null || item.requestBrief === undefined
    ? null
    : parseRequestBrief(item.requestBrief);
  if (requestBrief && requestBrief.aspectRatio !== aspectRatio) invalid();
  const qualityReview = item.qualityReview === null || item.qualityReview === undefined
    ? null
    : parseQualityReview(item.qualityReview);
  const qualityReviews = item.qualityReviews === undefined
    ? (qualityReview ? [qualityReview] : [])
    : array(item.qualityReviews, parseQualityReview);
  if (qualityReviews.length > 2) invalid();
  if (qualityReview && qualityReviews.length === 0) invalid();
  if (qualityReviews.length && qualityReview?.id !== qualityReviews[qualityReviews.length - 1].id) invalid();
  const attemptNumbers = qualityReviews
    .map((review) => review.attemptNumber)
    .filter((value): value is 1 | 2 => value !== null);
  if (new Set(attemptNumbers).size !== attemptNumbers.length
    || attemptNumbers.some((value, index) => index > 0 && value <= attemptNumbers[index - 1])) invalid();
  if (requestBrief && item.qualitySource !== "LEGACY") {
    qualityReviews.forEach((review) => validateReviewEvidence(review, requestBrief));
  }
  const qualityScore = item.qualityScore === undefined ? null : nullableNumber(item.qualityScore);
  const outputSize = item.outputSize === undefined ? undefined : object(item.outputSize);
  if (qualityScore !== null && (!Number.isInteger(qualityScore) || qualityScore < 0 || qualityScore > 100)) invalid();
  if (item.qualitySource !== "LEGACY" && (qualityStatus === "PASSED" || qualityStatus === "FAILED") && requestBrief) {
    if (!rootSourceAssetId || !qualityReview || !qualityReviews.length) invalid();
    if (qualityStatus === "PASSED" && (status !== "COMPLETED" || qualityReview.verdict !== "PASSED")) invalid();
    if (qualityStatus === "FAILED" && qualityReview.verdict !== "FAILED") invalid();
    if (qualityScore !== qualityReview.score) invalid();
  }
  return {
    id: string(item.id),
    sessionId: string(item.sessionId),
    toolCallId: string(item.toolCallId),
    sourceAssetId: string(item.sourceAssetId),
    rootSourceAssetId,
    parentGenerationId: nullableString(item.parentGenerationId),
    requestBrief,
    design: item.design === null || item.design === undefined ? null : parseDesign(item.design, string(item.id)),
    prompt: string(item.prompt),
    status: status as GenerationStatus,
    model: string(item.model),
    aspectRatio: aspectRatio as AgentGeneration["aspectRatio"],
    size: string(item.size),
    outputFormat: string(item.outputFormat),
    outputAssetId: nullableString(item.outputAssetId),
    humanAdoptedAt: nullableString(item.humanAdoptedAt),
    outputAsset: item.outputAsset === null || item.outputAsset === undefined ? null : parseAsset(item.outputAsset),
    outputSize: outputSize ? { width: number(outputSize.width), height: number(outputSize.height) } : undefined,
    errorCode: nullableString(item.errorCode),
    errorMessage: nullableString(item.errorMessage),
    providerRequestId: nullableString(item.providerRequestId),
    skillVersion: nullableString(item.skillVersion),
    qualityStatus: qualityStatus as QualityStatus,
    qualitySource: qualitySource as QualitySource,
    deliverable,
    qualityScore,
    attemptCount,
    qualityReview,
    qualityReviews,
    attempts: item.attempts === undefined ? [] : array(item.attempts, parseAttempt),
    createdAt: string(item.createdAt),
    updatedAt: string(item.updatedAt),
    completedAt: nullableString(item.completedAt),
  };
}

export async function requestJson<T>(
  path: string,
  init: RequestInit,
  parser: (value: unknown) => T,
  fetcher: AgentFetcher,
  baseUrl: string,
): Promise<T> {
  const response = await fetcher(`${baseUrl.replace(/\/$/, "")}${path}`, init);
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    if (response.ok) invalid();
  }
  if (!response.ok) {
    const detail = payload && typeof payload === "object" && "detail" in payload
      ? (payload as { detail?: unknown }).detail
      : null;
    throw new Error(typeof detail === "string" ? detail : `请求失败（${response.status}）`);
  }
  return parser(payload);
}

export async function loadCapability(
  fetcher: AgentFetcher = fetch,
  baseUrl = DEFAULT_API_BASE,
): Promise<AgentCapability> {
  return requestJson("/api/v1/capabilities/agent", { cache: "no-store" }, (value) => {
    const item = object(value);
    return {
      configured: boolean(item.configured),
      agentConfigured: boolean(item.agentConfigured),
      imageConfigured: boolean(item.imageConfigured),
      agentModel: string(item.agentModel),
      imageModel: string(item.imageModel),
      maxUploadBytes: number(item.maxUploadBytes),
      maxPaidToolsPerTurn: number(item.maxPaidToolsPerTurn),
    };
  }, fetcher, baseUrl);
}

export async function createSession(
  title = "新对话",
  fetcher: AgentFetcher = fetch,
  baseUrl = DEFAULT_API_BASE,
): Promise<AgentSession> {
  return requestJson("/api/v1/agent/sessions", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ title }),
  }, parseSession, fetcher, baseUrl);
}

export async function listSessions(
  fetcher: AgentFetcher = fetch,
  baseUrl = DEFAULT_API_BASE,
): Promise<AgentSession[]> {
  return requestJson("/api/v1/agent/sessions", { cache: "no-store" },
    (value) => array(value, parseSession), fetcher, baseUrl);
}

export async function loadSession(
  sessionId: string,
  fetcher: AgentFetcher = fetch,
  baseUrl = DEFAULT_API_BASE,
): Promise<AgentSessionDetail> {
  return requestJson(`/api/v1/agent/sessions/${encodeURIComponent(sessionId)}`, { cache: "no-store" }, (value) => {
    const item = object(value);
    return {
      session: parseSession(item.session),
      messages: array(item.messages, parseMessage),
      toolCalls: array(item.toolCalls, parseToolCall),
      generations: array(item.generations, parseGeneration),
    };
  }, fetcher, baseUrl);
}

export async function sendMessage(
  sessionId: string,
  content: string,
  file?: File,
  fetcher: AgentFetcher = fetch,
  baseUrl = DEFAULT_API_BASE,
  clientRequestId = crypto.randomUUID(),
  mode?: "local_white_background",
  styleReference?: File,
  target?: AgentGenerationTarget,
): Promise<AgentTurnResponse> {
  const body = new FormData();
  body.append("content", content);
  body.append("clientRequestId", clientRequestId);
  if (file) body.append("file", file);
  if (styleReference) body.append("styleReference", styleReference);
  if (mode) body.append("mode", mode);
  if (target) {
    body.append("generationAction", target.action);
    body.append("targetGenerationId", target.generationId);
  }
  return requestJson(`/api/v1/agent/sessions/${encodeURIComponent(sessionId)}/messages`, {
    method: "POST",
    body,
  }, (value) => {
    const item = object(value);
    return {
      userMessage: parseMessage(item.userMessage),
      assistantMessage: parseMessage(item.assistantMessage),
      toolCalls: array(item.toolCalls, parseToolCall),
      generation: item.generation === null || item.generation === undefined
        ? null
        : parseGeneration(item.generation),
    };
  }, fetcher, baseUrl);
}

export function sendLocalWhiteBackground(sessionId: string, file: File): Promise<AgentTurnResponse> {
  return sendMessage(sessionId, "本地做白底", file, undefined, undefined, undefined, "local_white_background");
}

export function sendGenerationAction(sessionId: string, content: string, target: AgentGenerationTarget) {
  return sendMessage(sessionId, content, undefined, undefined, undefined, undefined, undefined, undefined, target);
}

export function sendWithStyleReference(sessionId: string, content: string, product: File, reference: File) {
  return sendMessage(sessionId, content, product, undefined, undefined, undefined, undefined, reference);
}

export async function loadGeneration(
  generationId: string,
  fetcher: AgentFetcher = fetch,
  baseUrl = DEFAULT_API_BASE,
  includeDimensions = false,
): Promise<AgentGeneration> {
  const dimensions = includeDimensions ? "?includeDimensions=true" : "";
  return requestJson(`/api/v1/generations/${encodeURIComponent(generationId)}${dimensions}`, { cache: "no-store" },
    parseGeneration, fetcher, baseUrl);
}

export function retryGenerationQuality(generationId: string): Promise<AgentGeneration> {
  return requestJson(`/api/v1/generations/${encodeURIComponent(generationId)}/retry-quality`,
    { method: "POST" }, parseGeneration, fetch, DEFAULT_API_BASE);
}

export function adoptGeneration(generationId: string, adopted: boolean): Promise<AgentGeneration> {
  return requestJson(`/api/v1/generations/${encodeURIComponent(generationId)}/adoption`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ adopted }),
  }, parseGeneration, fetch, DEFAULT_API_BASE);
}

export function previewPromotionLayout(text: string, fetcher = fetch, baseUrl = DEFAULT_API_BASE) {
  return requestJson("/api/v1/generations/promotion-layout/preview", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
  }, (value) => {
    const layout = object(value);
    const aspectRatio = string(layout.aspectRatio);
    const productPercent = number(layout.productPercent);
    const footerPercent = number(layout.footerPercent);
    if (!ASPECT_RATIOS.has(aspectRatio) || productPercent <= 0 || footerPercent <= 0
      || productPercent + footerPercent >= 100) invalid();
    return { aspectRatio, productPercent, footerPercent, title: string(layout.title),
      price: string(layout.price), activity: string(layout.activity), borderColor: string(layout.borderColor),
      footerColor: string(layout.footerColor), accentColor: string(layout.accentColor),
      showPlatform: boolean(layout.showPlatform) };
  }, fetcher, baseUrl);
}

export function agentMediaUrl(opaqueName: string, baseUrl = DEFAULT_API_BASE): string {
  if (!/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(opaqueName) || opaqueName.includes("..")) {
    throw new Error("媒体标识无效");
  }
  return `${baseUrl.replace(/\/$/, "")}/media/${encodeURIComponent(opaqueName)}`;
}
