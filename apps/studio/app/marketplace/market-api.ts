import type { Spec } from "@grigo/renderer";
import { control } from "../api";

export const itemKinds = {
  template: "템플릿",
  article: "아티클",
  prompt: "프롬프트",
};
export type ItemKind = keyof typeof itemKinds;
export const licenses = [
  "GRiGO 자유 이용",
  "CC-BY-4.0",
  "CC0-1.0",
  "상업적 이용 가능(출처 표시)",
] as const;
export const reportReasons = {
  copyright: "저작권 침해",
  malicious: "악성 콘텐츠",
  spam: "스팸·광고",
  policy: "정책 위반",
  other: "기타",
};
export type ReportReason = keyof typeof reportReasons;
export const statusLabels: Record<string, string> = {
  pending: "심사 대기",
  approved: "승인",
  rejected: "반려",
  suspended: "배포 중단",
  superseded: "이전 버전",
  open: "처리 대기",
  resolved: "처리 완료",
  dismissed: "기각",
  upheld: "인용",
  denied: "기각",
};
export type SubmissionFields = {
  title: string;
  description: string;
  source: string;
  license: string;
  price: number;
  spec?: Spec | null;
  content?: string | null;
};
export type CreatorVersion = SubmissionFields & {
  version: number;
  status: "pending" | "approved" | "rejected" | "superseded";
  submittedAt: string;
  reviewedAt?: string | null;
  reviewNote?: string | null;
};
export type Suspension = { id: string; reason: string; createdAt: string };
export type CreatorAppeal = {
  id: string;
  itemId: string;
  target: "rejection" | "suspension";
  version?: number | null;
  suspendId?: string | null;
  reason: string;
  status: "open" | "upheld" | "denied";
  createdAt: string;
  decidedAt?: string | null;
  decisionNote?: string | null;
  restored?: boolean;
  itemStatus?: string;
};
export type CreatorReport = {
  id: string;
  itemId: string;
  reason: ReportReason;
  detail: string;
  status: "open" | "resolved" | "dismissed";
  createdAt: string;
  resolvedAt?: string | null;
  resolutionNote?: string | null;
};
export type CreatorItem = SubmissionFields & {
  id: string;
  kind: ItemKind;
  author: string;
  creatorId: string;
  currentVersion: number;
  publishedVersion?: number | null;
  publishedAt?: string | null;
  status: "pending" | "approved" | "rejected" | "suspended";
  updatedAt: string;
  versions: CreatorVersion[];
  appeals: CreatorAppeal[];
  reports?: CreatorReport[];
  activeSuspensions?: Suspension[];
  suspendId?: string;
  suspendReason?: string;
};

const messages: Record<string, string> = {
  INSUFFICIENT_CREDITS: "크레딧이 부족해요.",
  SITE_LIMIT: "사이트는 10개까지 만들 수 있어요.",
  MARKET_ALREADY_USED: "이미 사용한 콘텐츠는 환불할 수 없어요.",
  MARKET_REFUNDED: "이미 환불한 콘텐츠예요.",
  MARKET_ITEM_SUSPENDED:
    "배포가 중단된 콘텐츠예요. 사용하지 않은 유료 콘텐츠는 보관함에서 환불할 수 있어요.",
  CREATOR_ITEM_LIMIT: "제출한 작품은 최대 50개까지 등록할 수 있어요.",
  CREATOR_VERSION_LIMIT: "작품당 최대 50개 버전을 제출할 수 있어요.",
  CREATOR_ITEM_SUSPENDED: "배포 중단을 먼저 해결해 주세요.",
  CREATOR_OWNERSHIP_REQUIRED: "내 작품만 조회하거나 수정할 수 있어요.",
  SELF_REVIEW_FORBIDDEN: "본인 작품은 심사하거나 처리할 수 없어요.",
  OPERATOR_FOUNDER_LINK_REQUIRED: "운영자와 창업자 계정 연결을 확인해 주세요.",
  VERSION_SUPERSEDED: "더 최신 버전이 승인되어 이 버전은 처리할 수 없어요.",
  VERSION_ALREADY_REVIEWED:
    "이미 심사한 버전이에요. 목록을 다시 확인해 주세요.",
  REPORT_ALREADY_OPEN: "이 작품에 이미 처리 대기 중인 신고가 있어요.",
  REPORT_ALREADY_CLOSED: "이미 처리한 신고예요.",
  APPEAL_ALREADY_OPEN: "이미 처리 대기 중인 이의 제기가 있어요.",
  APPEAL_NOT_ALLOWED: "이 버전 또는 중단 건에는 이의를 제기할 수 없어요.",
  APPEAL_ALREADY_CLOSED: "이미 결정한 이의 제기예요.",
  CATALOG_ITEM_CANNOT_SUSPEND:
    "GRiGO 팀 상품은 이 화면에서 배포 중단할 수 없어요.",
  CREATOR_SUSPENSION_LIMIT: "중단 건수가 한도에 도달했어요.",
};

export class MarketError extends Error {
  constructor(
    readonly status: number,
    readonly detail: unknown,
  ) {
    super(
      typeof detail === "string" && messages[detail]
        ? messages[detail]
        : status === 422
          ? "입력 내용을 확인해 주세요. 출처·라이선스·필수 항목과 안전하지 않은 코드나 링크를 확인해 주세요."
          : "요청을 완료하지 못했어요. 다시 시도해 주세요.",
    );
  }
}

export async function marketRequest<T>(
  path = "",
  body?: object,
  key?: string,
  admin = false,
  signal?: AbortSignal,
): Promise<T> {
  const res = await fetch(
    control() + (admin ? "/v1/admin/marketplace" : "/v1/marketplace") + path,
    {
      credentials: "include",
      cache: "no-store",
      signal: signal ?? AbortSignal.timeout(10000),
      ...(body
        ? {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              ...(key ? { "Idempotency-Key": key } : {}),
            },
            body: JSON.stringify(body),
          }
        : {}),
    },
  );
  if (!res.ok) {
    const response = await res.json().catch(() => ({}));
    throw new MarketError(res.status, response.detail);
  }
  return res.json();
}

// 같은 본문의 접수 결과를 모르는 경우 새 키로 중복 제출하지 않는다.
export async function submitOnce<T>(
  user: string,
  path: string,
  body: object,
): Promise<T> {
  const hash = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(JSON.stringify(body)),
  );
  const digest = Array.from(new Uint8Array(hash), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
  const storage = `grigo-creator:${user}:${path}:${digest}`;
  const key = sessionStorage.getItem(storage) || crypto.randomUUID();
  sessionStorage.setItem(storage, key);
  const result = await marketRequest<T>(path, body, key);
  sessionStorage.removeItem(storage);
  return result;
}

export const dateLabel = (value?: string | null) =>
  value
    ? new Date(value).toLocaleString("ko-KR", {
        timeZone: "Asia/Seoul",
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "–";
