import { type FormConfig, offline, type PageKind, Spec } from "@grigo/renderer";
import demo from "../../../fixtures/demo.json";
import { heldLocation } from "./held-photos";
import { ANSWERS, Note, Question } from "./questions";
import { NOTES, QUESTIONS } from "./sample";
// 하루 동안의 페이지 반응. cta는 버튼을 본 사람과 그중 누른 사람,
// reach는 페이지 순서대로 각 부분을 본 사람이다. 마지막 부분까지 본 사람이 끝까지 본 사람이다.
export type Reaction = {
  cta?: { seen: number; clicked: number };
  reach?: { name: string; seen: number }[];
};
export type Report = Pick<
  typeof demo.b,
  "dailyVisitors" | "asOf" | "reportId"
> & {
  // 측정한 값이 아니라 만든 데이터인지
  synthetic?: boolean;
  // 아래는 서버가 시연용 보고에는 주지 않는 값. before는 전날의 반응이다.
  siteName?: string;
  before?: Reaction;
} & Reaction;
export type ButtonStat = {
  blockId: string;
  name: string;
  seen: number;
  clicked: number;
};
export type HourStat = {
  hour: number;
  visitors: number;
};
export type ReleaseStat = {
  releaseId: string;
  current: boolean;
  visitors: number;
  clicked: number;
  firstDay?: string;
  lastDay?: string;
};
export type ReportDetail = {
  days: 7 | 30;
  asOf: string;
  timezone: string;
  baseRelease: string;
  totalVisitorDays: number;
  hourlyVisitorDays: number;
  dailyVisitors: number[];
  reach?: { name: string; seen: number }[];
  cta?: { seen: number; clicked: number };
  buttons: ButtonStat[];
  hourly: HourStat[];
  releases: ReleaseStat[];
};
export type Proposal = {
  current: Spec;
  candidate: Spec;
  candidateHash: string;
  baseRelease: string;
  proposalId: string;
  // 미리 준비한 시안인지. false면 AI가 만든 시안이고 아래 세 값이 함께 온다.
  prepared?: boolean;
  title?: string;
  reason?: string;
  about?: string;
};
export type Job = {
  restoredBase?: string;
  restoredRevision?: number;
  conflict?: { releaseId: string; jobId: string };
  status: string;
  jobId: string;
  spec?: Spec;
  revision: number;
  // AI 수정에서 처리하지 못한 내용
  reason?: string;
  // 신청을 받게 해 달라는 요청이었다. 폼은 신청 받기 화면에서 만든다.
  form?: boolean;
  // 만든 뒤 알리는 확인할 점과 질문. 서버는 아직 보내지 않는다.
  notes?: Note[];
  questions?: Question[];
  errorCode?: string;
};
type Edit = {
  version?: number;
  baseRelease?: string;
  revision: number;
  spec: Spec;
  request: string;
  // 고른 블록 id
  selected?: string;
  fileIds?: string[];
};
export type UploadedFile = {
  fileId: string;
  name: string;
  kind: "image" | "text";
  size: number;
};
export const MAX_UPLOAD_FILES = 5;
const b = demo.b;
// 서버에 닿지 않으면 이 간격으로 다시 확인하고, 이 시간을 넘으면 멈춘다.
export const RETRY_MS = 2000,
  GIVE_UP_MS = 30_000;
function publicOrigin() {
  const value =
    process.env.NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN ?? "http://127.0.0.1:3001";
  const url = new URL(value);
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (
    (url.protocol !== "https:" && !(local && url.protocol === "http:")) ||
    url.username ||
    url.password ||
    url.pathname !== "/" ||
    url.search ||
    url.hash
  )
    throw new Error("Invalid NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN");
  return url.origin;
}
const publicSite = (site: string) => publicOrigin() + "/?site=founder-" + site;
// 화면에 보여줄 사이트 주소. 모의 실행의 공개 주소에는 페이지 내용이 함께 붙어 있어 그대로 보여주지 않는다.
export const addressOf = (site: string, publicUrl?: string) =>
  offline || !publicUrl ? publicSite(site) : publicUrl;
export const control = () =>
  (process.env.NEXT_PUBLIC_CONTROL_API || "http://127.0.0.1:8000").replace(
    /\/$/,
    "",
  );

// 창업자 로그인. 관리 API의 GET /v1/auth/me 응답과 같은 모양이다.
export type Provider = "google" | "kakao" | "naver";
// 서버의 GRIGO_ENABLE_NAVER와 짝을 맞춘다. 꺼져 있으면 네이버 버튼을 숨긴다.
export const naverEnabled = process.env.NEXT_PUBLIC_ENABLE_NAVER === "1";
export type Founder = {
  userId: string;
  provider: Provider;
  name: string | null;
  profileImageUrl: string | null;
  siteId: string | null;
};
// FE 모의 실행(관리 API 없음)에서만 쓰는 로그인 표시. 탭을 닫으면 지워진다.
const MOCK_LOGIN = "grigo-login";
// 제공자의 로그인 화면으로 보낸다. 로그인이 끝나면 관리 API가 Studio 첫 화면으로 돌려보낸다.
export function login(provider: Provider) {
  if (offline) {
    sessionStorage.setItem(MOCK_LOGIN, provider);
    location.replace("#");
    return;
  }
  location.href = control() + "/v1/auth/" + provider + "/start?entry=landing";
}
// 이 계정의 비공개 작업공간을 연다. 없으면 만들고, 다시 불러도 같은 것을 돌려준다.
export async function openSite(): Promise<Founder> {
  const res = await fetch(control() + "/v1/auth/site", {
    method: "POST",
    credentials: "include",
    cache: "no-store",
    signal: patience(),
  });
  if (!res.ok) throw new ApiError(res.status);
  return res.json();
}

// 로그인하지 않았으면 null이다.
export async function me(): Promise<Founder | null> {
  if (offline) {
    const provider = sessionStorage.getItem(MOCK_LOGIN) as Provider | null;
    return provider
      ? {
          userId: "mock-" + provider,
          provider,
          name: "송하우",
          profileImageUrl: null,
          siteId: provider === "kakao" ? "founder-b" : "founder-a",
        }
      : null;
  }
  const res = await fetch(control() + "/v1/auth/me", {
    credentials: "include",
    cache: "no-store",
    signal: patience(),
  });
  if (!res.ok)
    throw Error(res.status + " · 로그인 상태를 확인하지 못했습니다.");
  const body = await res.json();
  return body.userId ? body : null;
}
export const LOGOUT_FAILED = "로그아웃하지 못했어요. 잠시 후 다시 눌러 주세요.";
export async function logout() {
  if (offline) return sessionStorage.removeItem(MOCK_LOGIN);
  const res = await fetch(control() + "/v1/auth/logout", {
    method: "POST",
    credentials: "include",
    cache: "no-store",
  });
  if (!res.ok) throw Error(res.status + " · 로그아웃하지 못했습니다.");
}

// 서버가 오류로 답했을 때의 상태 코드를 함께 알린다. 연결이 끊기면 fetch의 오류가 그대로 온다.
class ApiError extends Error {
  constructor(
    readonly status: number,
    // 서버가 오류 본문에 적은 이유. 같은 상태 코드의 경우를 나눌 때 쓴다.
    readonly detail = "",
    // 형식이 틀린 요청(422)에서 서버가 짚은 첫 번째 칸의 자리
    readonly loc: (string | number)[] = [],
  ) {
    super(status + " · 요청을 확인하세요.");
  }
}
export const statusOf = (e: unknown) =>
  e instanceof ApiError ? e.status : undefined;
export const detailOf = (e: unknown) => (e instanceof ApiError ? e.detail : "");
export const locOf = (e: unknown) => (e instanceof ApiError ? e.loc : []);

export function heldPhotoPage(error: unknown) {
  if (statusOf(error) === 409) return heldLocation(detailOf(error));
}

export const stockPhotoMessages = {
  STOCK_PHOTO_UNAVAILABLE: "사용할 수 없는 공용 사진이 있어요. ‘색과 사진 바꾸기’에서 다른 사진을 고르고 ‘적용’을 눌러 주세요.",
  STOCK_PHOTO_CHECK_FAILED: "공용 사진을 확인하지 못했어요. 잠시 후 다시 시도해 주세요.",
};

// These requests never started a job. Refreshing or choosing a version cannot repair the content.
export function editIssue(error: unknown) {
  if (statusOf(error) === 409 && detailOf(error) === "RETIRED_SECTION_MIGRATION_REQUIRED")
    return "지금은 지원하지 않는 섹션이 있어요. AI로 고치려면 먼저 관리자에게 이 페이지의 섹션 변환을 요청해 주세요. 이번 요청은 이용 한도에서 차감되지 않았어요.";
  return stockPhotoIssue(error);
}

// A photo rejected before saving or publishing isn't a version conflict.
export function stockPhotoIssue(error: unknown) {
  const page = heldPhotoPage(error);
  if (page) {
    return "추가 페이지 /" + page.path + "의 " + page.sections + "번째 섹션에 " +
      stockPhotoMessages.STOCK_PHOTO_UNAVAILABLE + "\n" +
      "사진을 바꿀 수 없다면 편집한 글을 먼저 복사해 보관한 뒤 해당 섹션을 삭제해 주세요. 삭제할 수 없는 섹션이라면 메인 페이지 사진을 바꾼 뒤 추가 페이지를 다시 만들어 주세요.";
  }
  const held = /^STOCK_PHOTO_REPLACE_FIRST:([0-9,]*)$/.exec(detailOf(error));
  if (statusOf(error) === 409 && held) {
    const where = held[1] ? held[1].split(",").join(", ") + "번째 섹션에 " : "";
    return where + "사용할 수 없는 공용 사진이 있어요. 선택을 풀고 ‘공용 사진을 모두 바꿔줘’라고 요청해 주세요.";
  }
  if (statusOf(error) === 409 && /^STOCK_PHOTO_UNAVAILABLE(?::|$)/.test(detailOf(error)))
    return stockPhotoMessages.STOCK_PHOTO_UNAVAILABLE;
  if (statusOf(error) === 503 && detailOf(error) === "STOCK_PHOTO_CHECK_FAILED")
    return stockPhotoMessages.STOCK_PHOTO_CHECK_FAILED;
}

// 응답이 없으면 계속 기다리지 않는다.
const patience = () => AbortSignal.timeout(10_000);
async function request(
  site: string | null,
  path: string,
  body?: string | Blob,
  key?: string,
  signal?: AbortSignal,
  keepalive = false,
) {
  const binary = body instanceof Blob;
  const useSession = process.env.NEXT_PUBLIC_FOUNDER_AUTH_MODE === "oauth";
  return fetch(
    control() + "/v1/sites" + (site ? "/founder-" + site + "/" + path : ""),
    {
      method: body ? "POST" : "GET",
      credentials: "include",
      cache: "no-store",
      headers: {
        ...(useSession || !site || !["a","b"].includes(site) ? {} : { Authorization: "Bearer dev-" + site }),
        ...(body
          ? {
              "Content-Type": binary ? "application/octet-stream" : "application/json",
              "Idempotency-Key": key || crypto.randomUUID(),
            }
          : {}),
      },
      body,
      signal,
      keepalive,
    },
  );
}
// 한 탭의 메인·추가 페이지 저장은 keepalive 용량을 공유한다.
// 합계가 64KiB 한도에 가까워지면 새 저장은 일반 요청으로 바로 보낸다.
let keepaliveBytes = 0;
async function call(
  site: string | null,
  path: string,
  body?: unknown,
  key?: string,
  signal?: AbortSignal,
  keep = false,
) {
  const payload = body instanceof Blob ? body : body ? JSON.stringify(body) : undefined;
  const bytes = keep && typeof payload === "string" ? new Blob([payload]).size : 0;
  const reserved = keepaliveBytes + bytes < 60_000 ? bytes : 0;
  keepaliveBytes += reserved;
  try {
    const res = await request(site, path, payload, key, signal, reserved > 0);
    return await readJson(res);
  } finally {
    keepaliveBytes -= reserved;
  }
}
async function readJson(res: Response) {
  if (!res.ok) {
    const detail = await res.json().then((b) => b?.detail, () => "");
    throw new ApiError(
      res.status,
      typeof detail === "string" ? detail : "",
      Array.isArray(detail) ? detail[0]?.loc : undefined,
    );
  }
  return res.json();
}
// 서버에 저장한 이 사이트의 초안 하나. version은 저장할 때마다 오르며, 저장할 때 마지막으로 받은 값을 보낸다.
// FE 모의 실행에는 이 API가 없어 지금처럼 탭에만 남긴다.
export type SavedDraft = {
  // 다른 창의 공개를 확인하고 이 초안을 고른 경우에만 서버가 보관한다.
  baseRelease?: string;
  spec: Spec;
  jobId: string;
  revision: number;
  version: number;
  savedAt?: string;
};
export const loadDraft = (site: string): Promise<SavedDraft> =>
  call(site, "draft", undefined, undefined, patience());
export type EditorImage = {
  id: string;
  label: string;
  hero: boolean;
  source: "stock" | "upload";
};
export const imageMessages = {
  SITE_IMAGE_LIMIT: "모든 페이지에서 직접 올린 사진을 합쳐 50장까지 쓸 수 있어요. 한 장을 공용 사진이나 지금 쓰는 다른 사진으로 바꾸고 저장한 뒤 다시 시도해 주세요.",
  SITE_IMAGE_STORAGE_LIMIT: "복원용 사진을 포함해 250MB까지 보관할 수 있어요. 이미 쓰던 사진이나 더 작은 파일을 고르세요. 공간이 더 필요하면 관리자에게 문의해 주세요.",
  UNKNOWN_SITE_IMAGE: "이 사이트에서 사진을 찾지 못했어요. 색과 사진 바꾸기에서 다른 사진을 골라 주세요.",
  SITE_IMAGE_UNAVAILABLE: "지금 사용할 수 없는 사진이 있어요. 색과 사진 바꾸기에서 다른 사진을 골라 주세요.",
};
export function siteImageIssue(error: unknown) {
  const detail = detailOf(error);
  if (statusOf(error) === 409 && (detail === "SITE_IMAGE_LIMIT" ||
      detail === "SITE_IMAGE_STORAGE_LIMIT" || detail === "SITE_IMAGE_UNAVAILABLE"))
    return imageMessages[detail];
  if (statusOf(error) === 422 && detail === "UNKNOWN_SITE_IMAGE") return imageMessages[detail];
}
export const uploadsEnabled = (site: string) => !offline && /^(?:[ab]|[0-9a-f]{32})$/.test(site);
export async function uploadEditorImage(site: string, file: File, key: string, signal: AbortSignal) {
  if (!uploadsEnabled(site)) throw new ApiError(403);
  if (!file.size || file.name.length > 200 || /[/\\\x00-\x1f\x7f]/.test(file.name)) throw new ApiError(422);
  if (file.size > 5_000_000) throw new ApiError(413);
  if (!/\.(?:jpe?g|png|webp)$/i.test(file.name) ||
      (file.type && !/^image\/(?:jpe?g|png|webp)$/i.test(file.type))) throw new ApiError(415);
  const result = await call(site, "files?name=" + encodeURIComponent(file.name) + "&purpose=editor", file, key,
    AbortSignal.any([signal, AbortSignal.timeout(45_000)]));
  if (result?.kind !== "image" || !/^[0-9a-f]{32}$/.test(result.fileId)) throw new Error("invalid image response");
  return "asset_upload_" + result.fileId;
}
export async function editorImages(site: string, signal: AbortSignal): Promise<EditorImage[]> {
  if (!site || offline) return [];
  const { images } = await call(site, "editor-images", undefined, undefined,
    AbortSignal.any([signal, patience()]));
  return images.filter((image: EditorImage) =>
    typeof image.label === "string" && typeof image.hero === "boolean" &&
    ((image.source === "stock" && /^asset_stock_[A-Za-z0-9_-]+$/.test(image.id)) ||
      (image.source === "upload" && /^asset_upload_[a-f0-9]{32}$/.test(image.id))));
}
export async function editorPhoto(site: string, id: string, signal: AbortSignal) {
  if (!site || offline || !/^asset_upload_[a-f0-9]{32}$/.test(id))
    throw new Error("사진을 찾을 수 없어요.");
  const response = await request(site, "editor-images/" + id, undefined, undefined,
    AbortSignal.any([signal, patience()]));
  if (!response.ok || response.headers.get("Content-Type") !== "image/webp")
    throw new Error("사진을 불러오지 못했어요.");
  return response.blob();
}
// 같은 내용을 다시 보내도 안전해 Idempotency-Key가 필요 없다.
export const saveDraft = (
  site: string,
  draft: Omit<SavedDraft, "savedAt">,
): Promise<SavedDraft> =>
  call(site, "draft", draft, undefined, patience(), true);
// 서버가 다른 탭의 저장 때문에 거절했을 때의 이유. 다른 공개나 오래된 revision과 구분한다.
export const DRAFT_CHANGED = "draft changed elsewhere";
export const PAGE_LINKS_PAUSED =
  "지금은 페이지 연결을 저장하거나 공개할 수 없어요. 수정한 내용을 따로 보관하고 기능이 다시 켜지면 새로고침해 주세요.";
// site: 로그인한 계정의 사이트("a" 또는 "b"). 다른 사이트는 서버가 403으로 막는다.
export async function uploadFile(
  site: string,
  file: File,
  key: string,
): Promise<UploadedFile> {
  if (offline) {
    return {
      fileId: "mock-" + key,
      name: file.name,
      kind: /\.(jpe?g|png|webp)$/i.test(file.name) ? "image" : "text",
      size: file.size,
    };
  }
  const useSession = process.env.NEXT_PUBLIC_FOUNDER_AUTH_MODE === "oauth";
  const res = await fetch(
    control() +
      "/v1/sites/founder-" +
      site +
      "/files?name=" +
      encodeURIComponent(file.name),
    {
      method: "POST",
      credentials: "include",
      cache: "no-store",
      headers: {
        ...(useSession || !["a", "b"].includes(site)
          ? {}
          : { Authorization: "Bearer dev-" + site }),
        "Content-Type": "application/octet-stream",
        "Idempotency-Key": key,
      },
      body: file,
      signal: AbortSignal.timeout(30_000),
    },
  );
  if (!res.ok)
    throw new ApiError(
      res.status,
      await res.json().then(
        (b) => (typeof b?.detail === "string" ? b.detail : ""),
        () => "",
      ),
    );
  return res.json();
}
export const start = (
  site: string,
  // asked는 만들기 전에 물어봤다는 표시다. 만든 뒤에 다시 묻지 않는다.
  body: { prompt: string; asked?: true; fileIds?: string[]; version?: number },
  key: string,
): Promise<Job> =>
  offline
    ? Promise.resolve({
        jobId: String(Date.now()),
        status: "running",
        revision: 1,
      })
    : call(site, "generations", body, key);
// 만들기 전에 물을 것. 서버가 AI를 기다리는 시간(30초)보다 조금 더 기다린다.
export const askFirst = (
  site: string,
  prompt: string,
): Promise<{ questions: Question[]; errorCode?: string }> =>
  offline
    ? Promise.resolve({ questions: [] })
    : call(
        site,
        "questions",
        { prompt },
        undefined,
        AbortSignal.timeout(35_000),
      );
// FE 모의 실행의 수정 결과. 새로고침해도 이어서 조회할 수 있게 탭에 남긴다.
const MOCK_EDIT = "grigo-mock-edit";
// 결과는 새 작업이다. 화면의 현재 페이지를 보내므로 공개하지 않은 편집도 함께 고친다.
export async function edit(
  site: string,
  jobId: string,
  body: Edit,
  key: string,
): Promise<Job> {
  if (!offline) return call(site, "generations/" + jobId + "/edits", body, key);
  const id = String(Date.now());
  sessionStorage.setItem(MOCK_EDIT, JSON.stringify({ id, body }));
  return { jobId: id, status: "running", revision: 1 };
}
// 서버의 모의 모드처럼 고른 블록(없으면 첫 블록)의 글을 요청 문장으로 바꾼다. 색은 하지 못한 예로 쓴다.
function mockResult(id: string): Partial<Job> {
  const saved = JSON.parse(sessionStorage.getItem(MOCK_EDIT) || "null");
  if (saved?.id !== id)
    return { spec: demo.a.spec, notes: NOTES, questions: QUESTIONS };
  const { spec, request, selected }: Edit = saved.body;
  if (request === "mock:fail")
    return { status: "failed", errorCode: "GENERATION_FAILED" };
  if (request.includes("색"))
    return { spec, reason: "색은 아직 바꿀 수 없어요." };
  // 모아 보낸 답은 제목 대신 소개 글에 마지막 답을 넣어 바뀐 것만 보이게 한다.
  const answers = request.startsWith(ANSWERS);
  const text = answers
    ? request.split("\n").at(-1)!.replace(/^- /, "")
    : request;
  const target =
    selected ??
    (spec.blocks.find((b) => !answers || b.type === "card") ?? spec.blocks[0])
      .id;
  return {
    spec: {
      ...spec,
      blocks: spec.blocks.map((b) =>
        b.id === target ? { ...b, text: text.slice(0, 60) } : b,
      ),
    },
  };
}
export const poll = (site: string, id: string): Promise<Job> =>
  offline
    ? Promise.resolve({
        jobId: id,
        revision: 1,
        ...(Date.now() - Number(id) > 1800
          ? { status: "succeeded", ...mockResult(id) }
          : { status: "running" }),
      })
    : call(site, "generations/" + id, undefined, undefined, patience());
// 멈춘 작업을 서버에서도 취소한다. 이미 끝난 작업은 서버가 그대로 둔다.
// 화면은 먼저 멈췄으므로 취소하지 못해도 알리지 않는다. 늦은 결과는 화면에서 버린다.
export const cancel = (site: string, id: string): Promise<void> =>
  offline
    ? Promise.resolve()
    : call(site, "generations/" + id + "/cancel", {}).then(
        () => {},
        () => {},
      );
export const report = (site: string): Promise<Report> =>
  offline
    ? Promise.resolve(b)
    : call(site, "report", undefined, undefined, patience());
export const reportDetail = (
  site: string,
  days: 7 | 30,
): Promise<ReportDetail> =>
  call(site, "report/detail?days=" + days, undefined, undefined, patience());
export const proposal = (site: string, id: string): Promise<Proposal> =>
  offline
    ? Promise.resolve({ ...b, candidateHash: "local" })
    : // 처음 열 때는 서버가 AI의 답을 25초까지 기다린다.
      call(
        site,
        "reports/" + id + "/proposal",
        undefined,
        undefined,
        AbortSignal.timeout(35_000),
      );
export type HistoryEntry = {
  generation: number;
  releaseId: string;
  specHash: string;
  mainSpecHash?: string;
  restoredFrom: number | null;
};
export const releaseHistory = (site: string): Promise<HistoryEntry[]> =>
  call(site, "releases", undefined, undefined, patience());
export const releasePreview = (site: string, entry: HistoryEntry): Promise<{spec: Spec; pages: ExtraPage[]}> =>
  call(site, "releases/" + entry.generation + "/preview?targetHash=" + entry.specHash,
    undefined, undefined, patience());

export async function publish(site: string, body: object, key: string) {
  if (offline)
    return {
      requestId: key,
      status: "live",
      publicUrl:
        publicSite(site) +
        "&preview=v2" +
        (site === "a"
          ? "#" +
            encodeURIComponent(JSON.stringify((body as { spec: Spec }).spec))
          : ""),
    };
  const slow = "slug" in body || ("targetGeneration" in body && domainPublishing);
  const timeout = () => slow ? AbortSignal.timeout(240_000) : patience();
  let result = await call(site, "releases", body, key, timeout());
  const deadline = Date.now() + (slow ? 240_000 : 35_000);
  while (result.status === "pending" && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, slow ? 1200 : 300));
    result = await call(
      site,
      "releases/" + result.requestId,
      undefined,
      undefined,
      timeout(),
    );
  }
  return result;
}
// 지금 공개된 내용의 해시. 공개한 적이 없으면 undefined다. 이력은 최신순이라 첫 항목이 현재 공개본이다.
async function latestHash(site: string): Promise<string | undefined> {
  if (offline) return;
  const history = await releaseHistory(site);
  return history[0]?.mainSpecHash ?? history[0]?.specHash;
}
// 공개한 초안의 해시. 창업자 B의 이력은 개선안 적용 기록이고 초안 공개와 상관없어 조회하지 않는다.
export const publishedHash = async (site: string) =>
  site === "b" ? undefined : latestHash(site);
// 지금 공개된 내용이 개선 시안과 같으면 이미 적용한 것이다. 확인하지 못하면 적용하지 않은 것으로 본다.
export const isApplied = (site: string, candidate: Spec) =>
  Promise.all([latestHash(site), hashOf(candidate)]).then(
    ([now, next]) => now === next,
    () => false,
  );
// 서버의 spec_hash(packages/sitespec)와 같은 값. Python json.dumps(sort_keys=True)의 표기를 따른다.
export async function hashOf(spec: Spec) {
  const dump = (v: unknown): string =>
    Array.isArray(v)
      ? "[" + v.map(dump).join(", ") + "]"
      : v && typeof v === "object"
        ? "{" +
          Object.entries(v)
            .filter(([, x]) => x != null)
            .sort(([a], [b]) => (a < b ? -1 : 1))
            .map(([k, x]) => dump(k) + ": " + dump(x))
            .join(", ") +
          "}"
        : JSON.stringify(v).replace(
            /[\u007f-\uffff]/g,
            (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"),
          );
  const bytes = new TextEncoder().encode(dump(spec));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (x) =>
    x.toString(16).padStart(2, "0"),
  ).join("");
}
// 창업자가 자기 사이트를 볼 때 쓰는 주소. 공개 페이지는 이 표시가 있으면 방문자로 세지 않고 주소에서 지운다.
export function ownerUrl(url: string) {
  const next = new URL(url);
  next.searchParams.set("owner", "1");
  return next.href;
}
// 방문 기록을 모을지. 관리 API에 저장하고 처음에는 켜져 있다. FE 모의 실행에서는 이 브라우저에만 남긴다.
// 방문은 공개 API가 collect: true로 답한 사이트에서만 센다.
const COLLECT = "grigo-collect-";
export async function collects(site: string): Promise<boolean> {
  let off = false;
  try {
    off = localStorage.getItem(COLLECT + site) === "off";
  } catch {
    // 저장할 수 없는 브라우저에는 남긴 선택도 없다.
  }
  if (offline) return !off;
  if (!off) return (await call(site, "collect")).collect;
  // 서버에 저장하기 전에 이 브라우저에서 꺼 둔 선택을 한 번 옮긴다.
  await setCollects(site, false);
  localStorage.removeItem(COLLECT + site);
  return false;
}
export async function setCollects(site: string, on: boolean) {
  if (!offline) return void (await call(site, "collect", { collect: on }));
  try {
    if (on) localStorage.removeItem(COLLECT + site);
    else localStorage.setItem(COLLECT + site, "off");
  } catch {
    // 저장할 수 없는 브라우저에서는 이 화면을 닫을 때까지만 기억한다.
  }
}
// 방문자의 신청을 받고 있는지. 처음에는 꺼져 있다. FE 모의 실행에는 이 API가 없어 늘 꺼져 있다.
// 바꾸는 중에 화면을 나갔다 오면 바꾸기 전 값을 읽지 않게 끝날 때까지 기다린다.
let turning: Promise<unknown> = Promise.resolve();
// 끝났는지만 남긴다. 답을 남기면 방문자가 쓴 글이 로그아웃한 뒤에도 메모리에 쌓인다.
function hold(sent: Promise<unknown>) {
  turning = Promise.allSettled([turning, sent]).then(() => undefined);
}
export type InboxPage = {
  items: {
    submissionId: string;
    receivedAt: string;
    releaseId: string;
    status: "received";
    answers: { id: string; label: string; type: string; value: string }[];
  }[];
  next: string | null;
};

export function submissions(site: string, before: string | undefined, signal: AbortSignal): Promise<InboxPage> {
  const cursor = before ? "?before=" + encodeURIComponent(before) : "";
  return call(site, "submissions" + cursor, undefined, undefined, AbortSignal.any([signal, patience()]));
}

export async function takesForms(site: string): Promise<boolean> {
  if (offline) return false;
  await turning;
  return (await call(site, "forms", undefined, undefined, patience())).open;
}
export async function setTakesForms(site: string, open: boolean): Promise<boolean> {
  if (offline) return open;
  const timeout = domainPublishing ? AbortSignal.timeout(240_000) : patience();
  const sent = call(site, "forms", { open }, undefined, timeout);
  hold(sent);
  return (await sent).open;
}
// 방문자 로그인과 예약. 모의 실행에는 이 API가 없어 꺼져 있고, 바꾸려 하면 아직 켤 수 없는 서버처럼 답한다.
export type BookingSession = {
  sessionId: string;
  title: string;
  startsAt: string;
  endsAt: string;
  closesAt: string;
  cancelUntil: string;
  capacity: number;
  booked: number;
  open: boolean;
};
export type SessionInput = Omit<BookingSession, "sessionId" | "booked" | "closesAt" | "cancelUntil"> & {
  closesAt?: string;
  cancelUntil?: string;
};
export type BookingRecord = {
  bookingId: string;
  status: "confirmed" | "cancelled";
  cancelledBy: "member" | "founder" | null;
  title: string;
  startsAt: string;
  endsAt: string;
  name: string;
  phone: string;
};
// 템플릿에 필요한 기능의 상태. missing의 form은 신청 폼, open은 켜기가 남았다는 뜻이다.
export type ModuleState = {
  id: string;
  state: "ready" | "setup" | "unsupported";
  missing: ("form" | "open")[];
};
export async function siteModules(site: string): Promise<ModuleState[]> {
  if (offline) return [];
  await turning;
  return call(site, "modules", undefined, undefined, patience());
}
// customers는 방문자 로그인, booking은 예약 접수다.
export type VisitorSwitch = "customers" | "booking";
const live = (site: string, path: string, body?: unknown, key?: string) =>
  offline ? Promise.reject(new ApiError(503)) : call(site, path, body, key, patience());
export const isOpen = async (site: string, what: VisitorSwitch): Promise<boolean> =>
  !offline && (await live(site, what)).open;
export async function setOpen(site: string, what: VisitorSwitch, open: boolean): Promise<boolean> {
  const sent = live(site, what, { open });
  hold(sent);
  return (await sent).open;
}
export const bookingSessions = async (site: string): Promise<BookingSession[]> =>
  offline ? [] : live(site, "booking/sessions");
// id가 없으면 새로 만든다. 같은 key로 다시 보내면 하나만 생긴다.
export const saveSession = (
  site: string,
  session: SessionInput,
  key: string,
  id?: string,
): Promise<BookingSession> => live(site, "booking/sessions" + (id ? "/" + id : ""), session, key);
// 말에서 읽은 회차. 저장하지 않으므로 창업자가 확인하고 넣는다. 말하지 않은 값은 비어 있다.
export type ProposedSession = {
  title: string;
  startsAt: string;
  endsAt: string | null;
  capacity: number | null;
  closesAt: string | null;
  cancelUntil: string | null;
};
export const proposeSessions = (
  site: string,
  request: string,
): Promise<{ sessions: ProposedSession[]; reason: string | null }> =>
  offline
    ? Promise.resolve({ sessions: [], reason: "모의 실행에서는 AI가 시간을 만들지 않아요. 직접 더해 주세요." })
    : call(site, "booking/proposal", { request }, undefined, AbortSignal.timeout(35_000));
export const bookingRecords = async (
  site: string,
  before?: string,
): Promise<{ items: BookingRecord[]; next: string | null }> =>
  offline ? { items: [], next: null } : live(site, "bookings" + (before ? "?before=" + before : ""));
// 되돌릴 수 없다. 다시 보내도 처음 취소한 결과가 온다.
export const cancelBooking = (site: string, id: string): Promise<BookingRecord> =>
  live(site, "bookings/" + id + "/cancel", {});
// 방문자의 의견(리뷰와 설문). 모의 실행에는 이 API가 없어 예약처럼 비어 있고, 저장하거나 켤 수 없다.
export type VoiceQuestion = {
  id: string;
  type: "rating" | "choice" | "text" | "long";
  label: string;
  required: boolean;
  options?: string[] | null;
};
export type VoiceConfig = {
  review: { enabled: boolean; prompt: string; tags: string[]; requireComment: boolean };
  survey: { enabled: boolean; title: string; questions: VoiceQuestion[] };
  consentPurpose: string;
};
// config가 null이면 아직 저장한 적이 없다.
export type VoiceSettings = { open: boolean; voiceVersion: string | null; config: VoiceConfig | null };
export type VoiceKind = "review" | "survey";
// approved는 집계에 넣었다는 뜻이다. 페이지에 공개하지 않는다.
export type Moderation = "pending" | "approved" | "hidden";
export type VoiceEntry = {
  entryId: string;
  receivedAt: string;
  kind: VoiceKind;
  moderation: Moderation;
  payload: { rating?: number; comment?: string; tags?: string[] };
  surveyAnswers: { id: string; label: string; type: VoiceQuestion["type"]; value: string | number }[] | null;
  refinement: { status: "ready" | "needs_review" | "failed"; piiMasked: boolean };
};
export type VoiceFilter = { kind?: VoiceKind; moderation?: Moderation };
export type VoiceSummary = {
  approvedCount: number;
  pendingCount: number;
  hiddenCount: number;
  reviews: {
    count: number;
    averageRating: number | null;
    ratingDistribution: Record<string, number>;
    tagCounts: Record<string, number>;
  };
  surveys: { count: number; questionCounts: Record<string, Record<string, number>> };
};
// 바꾸는 중에 다시 읽으면 바꾸기 전 값이 온다. 신청 접수처럼 끝날 때까지 기다린다.
function change(site: string, path: string, body: unknown) {
  const sent = live(site, path, body);
  hold(sent);
  return sent;
}
export async function voiceSettings(site: string): Promise<VoiceSettings> {
  if (offline) return { open: false, voiceVersion: null, config: null };
  await turning;
  return live(site, "voice");
}
export const saveVoice = (site: string, config: VoiceConfig): Promise<VoiceSettings> =>
  change(site, "voice", config);
export const setVoiceOpen = async (site: string, open: boolean): Promise<boolean> =>
  (await change(site, "voice/open", { open })).open;
export async function voiceEntries(
  site: string,
  query: VoiceFilter & { before?: string },
  signal: AbortSignal,
): Promise<{ items: VoiceEntry[]; next: string | null }> {
  if (offline) return { items: [], next: null };
  await turning;
  const asked = new URLSearchParams(Object.entries(query).filter(([, value]) => value)).toString();
  return call(site, "voice/entries" + (asked && "?" + asked), undefined, undefined, AbortSignal.any([signal, patience()]));
}
export const moderateVoice = (site: string, id: string, moderation: Moderation): Promise<VoiceEntry> =>
  change(site, "voice/entries/" + id, { moderation });
export async function voiceSummary(site: string): Promise<VoiceSummary | undefined> {
  if (offline) return;
  await turning;
  return live(site, "voice/summary");
}
// AI가 쓴 폼. 저장하지 않으므로 창업자가 확인하고 페이지에 넣는다. 서버는 AI의 답을 25초까지 기다린다.
export const proposeForm = (
  site: string,
  request: string,
  spec: Spec,
): Promise<{ form?: FormConfig; reason?: string }> =>
  offline
    ? Promise.resolve({ reason: "모의 실행에서는 AI가 폼을 만들지 않아요. 직접 만들어 주세요." })
    : call(site, "forms/proposal", { request, spec }, undefined, AbortSignal.timeout(35_000));
// 신청해 보기. 서버는 실제 신청처럼 검사만 하고 저장하거나 알리지 않는다.
export const tryForm = (
  site: string,
  body: { form: FormConfig; answers: Record<string, string>; consent: boolean },
): Promise<Response> =>
  offline
    ? Promise.resolve(new Response(null, { status: 200 }))
    : request(site, "forms/trial", JSON.stringify(body), undefined, patience());
export type Publication = {
  latestRequestId?: string | null;
  status: "never" | "live" | "unpublished";
  reopenUntil: string | null;
};
export type ReleaseResult = {
  requestId: string;
  status: "live" | "failed" | "pending";
  errorCode?: string;
};

export function releaseResult(site: string, requestId: string): Promise<ReleaseResult> {
  return call(site, "releases/" + encodeURIComponent(requestId), undefined, undefined, patience());
}

export async function publication(site: string, includeRequest = false): Promise<Publication> {
  return call(site, includeRequest ? "publication?includeRequest=true" : "publication", undefined, undefined, AbortSignal.timeout(60_000));
}
// 공개를 내렸으면 바로 다시 열 수 있는 마지막 시각. 아니면 빈 값이다.
export async function closedUntil(site: string): Promise<string> {
  if (offline) return "";
  return (await publication(site)).reopenUntil ?? "";
}

export class PublicationUnknown extends Error {
  constructor() {
    super("공개 상태를 확인하지 못했어요. 새로고침해서 확인해 주세요.");
  }
}

async function changePublication(site: string, action: "unpublish" | "reopen", slug?: string, key?: string) {
  try {
    return (await call(site, action, slug ? { slug } : {}, key, AbortSignal.timeout(240_000))) as Publication;
  } catch (error) {
    const status = statusOf(error);
    if ((status && status < 500) || stockPhotoIssue(error)) throw error;
    // 응답만 유실됐을 수 있으므로 변경을 재전송하지 않고 서버 상태를 확인한다.
    return checkPublication(site);
  }
}

async function checkPublication(site: string) {
  try {
    return await publication(site);
  } catch (error) {
    if (statusOf(error) === 401) throw error;
    throw new PublicationUnknown();
  }
}

const REOPEN_DAYS = 7;
const mocked = () => new Promise((resolve) => setTimeout(resolve, 600));
// 돌려준 시각까지는 바로 다시 열 수 있다. 이미 내린 사이트면 서버가 처음 정한 시각을 돌려준다.
export async function unpublish(site: string): Promise<string> {
  if (offline) {
    await mocked();
    return new Date(Date.now() + REOPEN_DAYS * 86_400_000).toISOString();
  }
  const now = await changePublication(site, "unpublish");
  if (now.status !== "unpublished" || !now.reopenUntil)
    throw Error("공개를 내리지 못했습니다.");
  return now.reopenUntil;
}
// 마지막으로 공개한 내용을 그대로 다시 연다. 그 뒤에 고친 내용은 반영하지 않는다.
export async function reopen(site: string, slug?: string, key?: string) {
  if (offline) {
    await mocked();
    return "";
  }
  try {
    const now = await changePublication(site, "reopen", slug, key);
    if (now.status !== "live") throw Error("사이트를 다시 열지 못했습니다.");
    return "";
  } catch (error) {
    if (statusOf(error) !== 409 || ["DOMAIN_TAKEN", "PAGE_LINKS_NOT_ENABLED"].includes(detailOf(error)) || stockPhotoIssue(error))
      throw error;
    // 기한 만료와 게시 진행 중 모두 409다. 다른 탭에서 이미 열었을 수도 있다.
    const now = await checkPublication(site);
    if (now.status === "live") return "";
    if (now.status === "unpublished" && now.reopenUntil) return now.reopenUntil;
    throw new PublicationUnknown();
  }
}

export const domainPublishing =
  !offline && process.env.NEXT_PUBLIC_DOMAIN_PUBLISH === "1";
// 로컬 다중 페이지는 기존 방문자 주소를 쓴다. 도메인 등록·조회는 켜지 않는다.
export const localPageLinks =
  !offline && !domainPublishing && process.env.NEXT_PUBLIC_PAGE_LINKS === "1";
export const namedAddress = (slug: string) => "https://" + slug + ".grigo.site/";
export const validSlug = (slug: string) =>
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(slug) && !slug.startsWith("xn--");
export type Workspace = { siteId: string; name: string };
export type ExtraPage = {
  title: string;
  path: string;
  spec: Spec;
  // 예전 주소는 화면을 여는 것만으로 바꾸거나 저장하지 않는다.
  pageId?: string;
  kind?: PageKind;
};
type PageList = { version: number; pages: ExtraPage[]; changed: boolean; linksEnabled?: true };

export const ownedSites = (): Promise<Workspace[]> =>
  call(null, "", undefined, undefined, patience());
export const createSite = (name: string, key: string): Promise<Workspace> =>
  call(null, "", { name }, key, patience());
export const domains = (site: string): Promise<{ primary: string | null; primaryUrl?: string | null; slugs: string[] }> =>
  call(site, "domains", undefined, undefined, AbortSignal.timeout(60_000));
export const checkDomain = (site: string, slug: string): Promise<{available: boolean; reason?: string}> =>
  call(site, "domains/" + encodeURIComponent(slug), undefined, undefined, AbortSignal.timeout(60_000));
export const sitePages = (site: string, pages?: ExtraPage[], version?: number): Promise<PageList> =>
  call(site, "pages", pages ? { pages, version } : undefined, undefined, patience(), !!pages);
