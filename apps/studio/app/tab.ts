import type { Draft } from "./editor";

// 새로고침하거나 다시 로그인해도 이어 가도록 이 탭에 남기는 값의 이름. 로그아웃하거나 계정이 바뀌면 함께 지운다.
export const TAB = {
  user: "grigo-user",
  // 지금 초안을 만든 작업과 처음 요청한 문장
  job: "grigo-job",
  prompt: "grigo-prompt",
  // 지금 화면의 초안. 서버에도 1초 뒤 저장하지만, 저장하지 못한 편집은 여기에만 있다.
  draft: "grigo-draft",
  // 서버에 저장한 초안의 번호. 이 탭이 마지막으로 받은 값이다. 되돌리기 기록과 따로 둔다.
  version: "grigo-version",
  // 서버에 없는 편집이 있는 초안의 작업 번호. 새로고침해 되살렸을 때 닫으면 묻는 데 쓴다.
  unsaved: "grigo-unsaved",
  // 저장을 보냈지만 결과를 확정하지 못한 것들의 번호와 내용의 짧은 값. 늦게 닿은 내 저장을 다른 창의 것과 가려낸다.
  saving: "grigo-saving",
  // 고치던 요청과 고치기 전 초안
  fix: "grigo-edit",
  // 지금 초안이 새로 만든 뒤 아직 공개하지 않은 페이지라는 표시. AI가 고치면 작업 번호가 바뀌어 번호로는 알 수 없다.
  fresh: "grigo-new",
  // 공개를 요청한 초안들. 응답을 받지 못했을 때 이 탭이 공개한 것인지 알아보는 데 쓴다.
  sent: "grigo-sent",
};
type Kept = Draft & { prompt: string };
export const keepDraft = (draft: Kept) =>
  sessionStorage.setItem(TAB.draft, JSON.stringify(draft));
export const keptDraft = (): Kept | null =>
  JSON.parse(sessionStorage.getItem(TAB.draft) || "null");
export const sentDrafts = (): Draft[] =>
  JSON.parse(sessionStorage.getItem(TAB.sent) || "[]");
// 앞 요청의 결과를 모르는 채 고쳐서 다시 보낼 수 있어 같은 번호의 기록은 모두 남긴다.
export const keepSent = ({ spec, jobId, revision }: Draft) =>
  sessionStorage.setItem(
    TAB.sent,
    JSON.stringify([
      ...sentDrafts().filter(
        (d) => d.jobId === jobId && d.revision === revision,
      ),
      { spec, jobId, revision },
    ]),
  );
export function forget() {
  for (const key of Object.values(TAB)) sessionStorage.removeItem(key);
}
