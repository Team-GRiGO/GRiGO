import type { Draft } from "./editor";

// 새로고침해도 이어 가도록 이 탭에 남기는 값의 이름. 로그아웃하거나 계정이 바뀌면 함께 지운다.
export const TAB = {
  user: "grigo-user",
  // 지금 초안을 만든 작업과 처음 요청한 문장
  job: "grigo-job",
  prompt: "grigo-prompt",
  // 지금 화면의 초안. 공개하지 않은 직접 편집은 서버에 없어 여기에만 있다.
  draft: "grigo-draft",
  // 고치던 요청과 고치기 전 초안
  fix: "grigo-edit",
  // 지금 초안이 새로 만든 뒤 아직 공개하지 않은 페이지라는 표시. AI가 고치면 작업 번호가 바뀌어 번호로는 알 수 없다.
  fresh: "grigo-new",
};
type Kept = Draft & { prompt: string };
export const keepDraft = (draft: Kept) =>
  sessionStorage.setItem(TAB.draft, JSON.stringify(draft));
export const keptDraft = (): Kept | null =>
  JSON.parse(sessionStorage.getItem(TAB.draft) || "null");
export function forget() {
  for (const key of Object.values(TAB)) sessionStorage.removeItem(key);
}
