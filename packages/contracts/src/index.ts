export const TASK_STATUSES = [
  "DRAFT",
  "QUEUED",
  "RUNNING",
  "NEEDS_REVIEW",
  "APPROVED",
  "REJECTED",
  "FAILED",
  "CANCELED",
] as const;

export type TaskStatus = (typeof TASK_STATUSES)[number];
export type Role = "ADMIN" | "CREATOR" | "REVIEWER" | "VIEWER";
export type ArtifactKind = "IMAGE" | "VIDEO" | "DOCUMENT";

export interface SkillManifest {
  id: string;
  name: string;
  version: string;
  category: "image" | "video" | "analysis";
  description: string;
  inputSchema: Record<string, unknown>;
  outputSchema: Record<string, unknown>;
  requiredCapabilities: string[];
  estimatedCost: number;
}

export interface DesignTask {
  id: string;
  skillId: string;
  creatorId: string;
  title: string;
  status: TaskStatus;
  progress: number;
  createdAt: string;
}

export interface ReviewItem {
  id: string;
  title: string;
  skillName: string;
  submittedAt: string;
  thumbnail: string;
}

export interface DashboardData {
  greeting: string;
  skills: SkillManifest[];
  tasks: DesignTask[];
  reviews: ReviewItem[];
  summary: {
    created: number;
    running: number;
    completed: number;
    pendingReview: number;
  };
}

export type LayerType = "text" | "image" | "background";

export interface DesignLayer {
  id: string;
  name: string;
  type: LayerType;
  visible: boolean;
  locked: boolean;
  x: number;
  y: number;
  width: number;
  height: number;
  opacity: number;
  content?: string;
  sourceUrl?: string;
  color?: string;
  fontSize?: number;
  fontWeight?: number;
  rotation?: number;
  border?: { width: number; color: string };
  shadow?: { blur: number; offsetX: number; offsetY: number; color: string };
  shape?: "ellipse";
}

export interface DesignDocument {
  id: string;
  title: string;
  width: number;
  height: number;
  layers: DesignLayer[];
  version: number;
  reviewStatus: "DRAFT" | "NEEDS_REVIEW" | "APPROVED" | "REJECTED";
  measurements?: {
    product_percent: number;
    footer_percent: number;
    product_footer_gap_px: number;
  };
}

export const GENERATION_STATUSES = ["QUEUED", "RUNNING", "COMPLETED", "FAILED"] as const;
export type GenerationStatus = (typeof GENERATION_STATUSES)[number];
export const QUALITY_STATUSES = ["UNREVIEWED", "PENDING", "REVIEWING", "REPAIRING", "PASSED", "FAILED", "ERROR"] as const;
export type QualityStatus = (typeof QUALITY_STATUSES)[number];
export const QUALITY_SOURCES = ["MODEL", "LOCAL", "LEGACY"] as const;
export type QualitySource = (typeof QUALITY_SOURCES)[number];
export const QUALITY_SEVERITIES = ["MINOR", "MAJOR", "CRITICAL"] as const;
export type QualitySeverity = (typeof QUALITY_SEVERITIES)[number];
export const QUALITY_VERDICTS = ["PASSED", "FAILED", "ERROR"] as const satisfies readonly QualityStatus[];
export type AgentMessageRole = "USER" | "ASSISTANT" | "TOOL";
export type AgentAssetKind = "UPLOAD" | "GENERATION";
export type ToolCallStatus = "PENDING" | "COMPLETED" | "FAILED" | "REJECTED";

export interface AgentCapability {
  configured: boolean;
  agentConfigured: boolean;
  imageConfigured: boolean;
  agentModel: string;
  imageModel: string;
  maxUploadBytes: number;
  maxPaidToolsPerTurn: number;
}

export interface AgentGenerationTarget {
  action: "edit" | "retry";
  generationId: string;
}

export interface AgentSession {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
}

export interface AgentMessage {
  id: string;
  sessionId: string;
  role: AgentMessageRole;
  content: string;
  clientRequestId: string | null;
  skillVersion: string | null;
  createdAt: string;
}

export interface AgentAsset {
  id: string;
  sessionId: string;
  kind: AgentAssetKind;
  mediaType: string;
  originalName: string | null;
  opaqueName: string;
  sizeBytes: number;
  createdAt: string;
}

export interface AgentToolCall {
  id: string;
  sessionId: string;
  messageId: string;
  toolName: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown> | null;
  status: ToolCallStatus;
  createdAt: string;
  completedAt: string | null;
}

export interface QualityDefect {
  code: "PRODUCT_STRUCTURE" | "HAND_ANATOMY" | "HUMAN_ANATOMY" | "TEXT_LOGO" | "COLOR_MATERIAL" | "COMPOSITION" | "ARTIFACT" | "WATERMARK";
  severity: QualitySeverity;
  region: string;
  evidence: string;
  repairInstruction: string;
}

export type RequirementCategory = "TEXTURE_DETAIL" | "SCENE_COLOR" | "COMPOSITION_LAYOUT" | "DETAIL_CLEANUP" | "OTHER";
export const REQUIREMENT_STATUSES = ["PASS", "PARTIAL", "FAIL"] as const;
export type RequirementStatus = (typeof REQUIREMENT_STATUSES)[number];
export type PreservationCode = "PRODUCT_STRUCTURE" | "TEXT_LOGO" | "COLOR_MATERIAL" | "UNREQUESTED_CHANGE";
export const PRESERVATION_STATUSES = ["PASS", "FAIL"] as const satisfies readonly RequirementStatus[];

export interface EditRequirement {
  id: string;
  category: RequirementCategory;
  label: string;
  instruction: string;
  acceptanceCriteria: string;
}

export interface RequestBrief {
  styleReferenceAssetId?: string;
  requiredChanges: EditRequirement[];
  preserveRules: string[];
  forbiddenChanges: string[];
  aspectRatio: "1:1" | "3:4" | "4:3" | "16:9" | "9:16";
}

export interface RequirementCheck {
  requirementId: string;
  status: RequirementStatus;
  evidence: string;
}

export interface PreservationCheck {
  code: PreservationCode;
  status: (typeof PRESERVATION_STATUSES)[number];
  evidence: string;
}

export interface QualityReview {
  id: string;
  attemptId: string | null;
  attemptNumber: 1 | 2 | null;
  verdict: (typeof QUALITY_VERDICTS)[number];
  score: number | null;
  requirementChecks: RequirementCheck[];
  preservationChecks: PreservationCheck[];
  defects: QualityDefect[];
  summary: string;
  reviewerRequestId: string | null;
  createdAt: string;
}

export interface GenerationAttempt {
  id: string;
  attemptNumber: 1 | 2;
  inputAssetId: string;
  outputAssetId: string | null;
  prompt: string;
  providerRequestId: string | null;
  status: "RUNNING" | "COMPLETED" | "FAILED";
  createdAt: string;
  completedAt: string | null;
}

export interface AgentGeneration {
  id: string;
  sessionId: string;
  toolCallId: string;
  sourceAssetId: string;
  rootSourceAssetId: string | null;
  parentGenerationId: string | null;
  requestBrief: RequestBrief | null;
  design?: DesignDocument | null;
  prompt: string;
  status: GenerationStatus;
  model: string;
  aspectRatio: "1:1" | "3:4" | "4:3" | "16:9" | "9:16";
  size: string;
  outputFormat: string;
  outputAssetId: string | null;
  humanAdoptedAt?: string | null;
  outputAsset: AgentAsset | null;
  outputSize?: { width: number; height: number };
  errorCode: string | null;
  errorMessage: string | null;
  providerRequestId: string | null;
  skillVersion: string | null;
  qualityStatus: QualityStatus;
  qualitySource: QualitySource;
  deliverable: boolean;
  qualityScore: number | null;
  attemptCount: number;
  qualityReview: QualityReview | null;
  qualityReviews: QualityReview[];
  attempts: GenerationAttempt[];
  createdAt: string;
  updatedAt: string;
  completedAt: string | null;
}

export interface AgentSessionDetail {
  session: AgentSession;
  messages: AgentMessage[];
  toolCalls: AgentToolCall[];
  generations: AgentGeneration[];
}

export interface AgentTurnResponse {
  userMessage: AgentMessage;
  assistantMessage: AgentMessage;
  toolCalls: AgentToolCall[];
  generation: AgentGeneration | null;
}

export interface CanaryCompletionRequest {
  skillVersionId: string;
  metrics: {
    success_rate: number;
    critical_failure_rate: number;
    cost_estimate: number;
  };
}

export const STATUS_LABELS = {
  generation: {
    QUEUED: "排队中",
    RUNNING: "生成中",
    COMPLETED: "生成完成",
    FAILED: "生成失败",
  } satisfies Record<GenerationStatus, string>,
  quality: {
    UNREVIEWED: "未质检",
    PENDING: "等待质检",
    REVIEWING: "自动质检中",
    REPAIRING: "自动修复中",
    PASSED: "质检通过",
    FAILED: "质检未通过",
    ERROR: "质检未完成",
  } satisfies Record<QualityStatus, string>,
  delivery: {
    ADOPTED: "已人工确认",
    LEGACY: "历史结果 · 未执行新版自动质检",
    LOCAL: "本地合成 · 未经模型质检",
    AVAILABLE: "可用",
    INTERRUPTED: "任务中止",
  },
  requirements: {
    PASS: "已完成",
    PARTIAL: "部分完成",
    FAIL: "未完成",
  } satisfies Record<RequirementStatus, string>,
  preservation: {
    PASS: "已保持",
    FAIL: "未保持",
  } satisfies Record<PreservationCheck["status"], string>,
  severity: {
    MINOR: "轻微",
    MAJOR: "严重",
    CRITICAL: "关键",
  } satisfies Record<QualitySeverity, string>,
  designKit: {
    SUBMITTING: "正在提交",
    PROCESSING: "美图处理中",
    COMPLETED: "已生成",
    PARTIAL: "部分成图",
    FAILED: "任务失败",
    UNKNOWN: "提交待核对",
  },
  skill: {
    DRAFT: "草稿",
    EVALUATING: "评估中",
    PENDING_APPROVAL: "待审批",
    CANARY: "灰度中",
    ACTIVE: "已激活",
    RETIRED: "已退役",
  },
  learningDecision: {
    AUTO_CANARY: "自动进入灰度",
    PENDING_APPROVAL: "待审批",
    APPROVED_CANARY: "已批准进入灰度",
    REJECTED: "提案被拒绝",
    REJECTED_BY_USER: "用户已拒绝",
  },
  risk: {
    LOW: "低风险",
    MEDIUM: "中风险",
    HIGH: "高风险",
  },
  memorySource: {
    EXPLICIT: "明确偏好",
    OBSERVED: "观察记录",
  },
  auditActor: {
    USER: "用户",
    HUMAN: "用户",
    AGENT: "智能体",
    SYSTEM: "系统",
  },
  auditTarget: {
    MEMORY: "长期记忆",
    QUALITY_MEMORY: "质量缺陷记忆",
    REQUIREMENT_MEMORY: "要求类别记忆",
    PROPOSAL: "改进提案",
    SKILL_VERSION: "技能版本",
    GENERATION: "图片生成任务",
  },
  auditEvent: {
    MEMORY_CAPTURED: "保存长期记忆",
    MEMORY_UPDATED: "更新记忆",
    MEMORY_DELETED: "删除记忆",
    QUALITY_DEFECT_RECORDED: "记录质量缺陷",
    REQUIREMENT_FAILURE_RECORDED: "记录要求未通过",
    USER_DEFECT_REPORTED: "用户反馈缺陷",
    SKILL_PROPOSED: "提交改进提案",
    PROPOSAL_APPROVED: "批准进入灰度",
    PROPOSAL_REJECTED: "拒绝改进提案",
    SKILL_ACTIVATED: "激活技能版本",
    CANARY_ROLLED_BACK: "灰度未通过",
    SKILL_ROLLED_BACK: "回滚技能版本",
    GENERATION_ADOPTED: "人工采用候选图",
    GENERATION_ADOPTION_REVOKED: "撤销采用候选图",
  },
} as const;

export type DesignKitSuiteStatus = keyof typeof STATUS_LABELS.designKit;

export interface DesignKitCapability {
  configured: boolean;
  tokenSource: "environment" | "runtime" | null;
}
export type LearningMemorySource = keyof typeof STATUS_LABELS.memorySource;
export type SkillVersionStatus = keyof typeof STATUS_LABELS.skill;
export type LearningProposalDecision = keyof typeof STATUS_LABELS.learningDecision;
export type LearningRiskLevel = keyof typeof STATUS_LABELS.risk;

export const QUALITY_DEFECT_LABELS = {
  PRODUCT_STRUCTURE: "商品结构",
  HAND_ANATOMY: "手部结构",
  HUMAN_ANATOMY: "人体结构",
  TEXT_LOGO: "文字与品牌",
  COLOR_MATERIAL: "颜色与材质",
  COMPOSITION: "构图",
  ARTIFACT: "生成瑕疵",
  WATERMARK: "水印",
} as const satisfies Record<QualityDefect["code"], string>;

export const REQUIREMENT_CATEGORY_LABELS = {
  TEXTURE_DETAIL: "纹理细节",
  SCENE_COLOR: "场景与色彩",
  COMPOSITION_LAYOUT: "构图与布局",
  DETAIL_CLEANUP: "细节清理",
  OTHER: "其他要求",
} as const satisfies Record<RequirementCategory, string>;
