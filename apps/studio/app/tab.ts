import type { Draft } from "./editor";
import type { Question } from "./questions";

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
  // 만들기 전에 묻는 중인 요청과 답. 접수되거나 멈추거나 초안이 열려 있게 되면 지운다.
  ask: "grigo-ask",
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
export type Asked = {
  // 처음 요청. 답을 마친 뒤에는 답을 붙인 요청
  text: string;
  // 답하는 중
  list?: Question[];
  at?: number;
  answers?: string[];
  // 입력창에 쓰던 답
  input?: string;
  // 답을 마친 뒤. 생성 요청의 asked:true
  asked?: boolean;
  // 접수됐는지 모르는 요청의 idempotency 키. 되살린 뒤 같은 글을 다시 보내면 이 키로 간다.
  key?: string;
  // 그 키로 처음 보낸 초안 version. 다르게 보내면 서버가 다른 요청으로 보고 거절한다.
  version?: number;
};
export const keepAsk = (ask: Asked) =>
  sessionStorage.setItem(TAB.ask, JSON.stringify(ask));
// 읽을 수 없는 값은 없는 것으로 보고, 질문만 깨졌으면 요청 문장이라도 돌려준다.
export function keptAsk(): Asked | null {
  try {
    const kept: Asked | null = JSON.parse(
      sessionStorage.getItem(TAB.ask) || "null",
    );
    if (!kept || typeof kept.text !== "string" || !kept.text) return null;
    const { text, asked, key, list, at, answers } = kept;
    const version = Number.isInteger(kept.version) ? kept.version : undefined;
    const whole =
      Array.isArray(list) &&
      Array.isArray(answers) &&
      list.length === answers.length &&
      !!list[at ?? -1]?.text;
    return whole ? kept : { text, asked, key, version };
  } catch {
    return null;
  }
}
export function forget() {
  for (const key of Object.values(TAB)) sessionStorage.removeItem(key);
}
