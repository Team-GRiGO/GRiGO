// @vitest-environment jsdom
import React, { useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Voice, type VoiceDraft } from "./voice";
import type { Founder, VoiceConfig } from "./api";

const config: VoiceConfig = {
  review: { enabled: true, prompt: "수리는 어떠셨나요?", tags: ["빨라요", "친절해요"], requireComment: false },
  survey: {
    enabled: true,
    title: "이용 설문",
    questions: [
      { id: "q1", type: "rating", label: "맡기기 편했나요?", required: true, options: null },
      { id: "q7", type: "choice", label: "어떤 일로 오셨나요?", required: true, options: ["점검", "펑크"] },
    ],
  },
  consentPurpose: "안내를 개선하는 데 사용",
};
const entry = (id: string, more: object = {}) => ({
  entryId: id,
  receivedAt: "2026-12-31T00:00:00Z",
  releaseId: "r1",
  voiceVersion: "v1",
  kind: "review",
  memberId: null,
  moderation: "pending",
  payload: { rating: 5, comment: "후기 " + id, tags: ["빨라요"] },
  surveyAnswers: null,
  refinement: { status: "ready", redactedSummary: "", rating: 5, normalizedChoices: {}, piiMasked: false },
  ...more,
});
const counts = (pending = 1, approved = 0) => ({
  releaseId: null, voiceVersion: null, surveyVersion: "s",
  approvedCount: approved, pendingCount: pending, hiddenCount: 0,
  reviews: { count: 0, averageRating: null, ratingDistribution: {}, tagCounts: {} },
  surveys: { count: 0, questionCounts: {} },
});
const error = (status: number, detail: unknown = "") => Response.json({ detail }, { status });

// 요청을 "GET voice/entries?kind=review"처럼 적고, 시험이 정한 답을 준다.
type Answer = (body: any, url: string) => unknown;
let asked: string[] = [];
let answers: Record<string, Answer> = {};
// 이 브라우저에 로그인한 계정의 사이트
let signed = "a";
beforeEach(() => {
  vi.stubGlobal("React", React);
  asked = [];
  signed = "a";
  answers = {
    "GET auth/me": () => founderOf(signed),
    "GET voice": () => ({ open: true, voiceVersion: "v1", config }),
    "GET voice/summary": () => counts(),
    "GET voice/entries": () => ({ items: [entry("a")], next: null }),
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = (init.method ?? "GET") + " " + url.replace(/.*\/v1\/(sites\/founder-[^/]+\/)?/, "");
    asked.push(path);
    const made = await answers[path.split("?")[0]](init.body && JSON.parse(String(init.body)), url);
    return made instanceof Response ? made : Response.json(made);
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const founderOf = (site: string): Founder => ({
  userId: "user-" + site, provider: "google", name: "", profileImageUrl: null, siteId: "founder-" + site,
});
function Tab({ site = "a", url, onExpired = () => {} }: { site?: string; url?: string; onExpired?: () => void }) {
  const [draft, setDraft] = useState<VoiceDraft>();
  return <Voice founder={founderOf(site)} url={url} draft={draft} onDraft={setDraft} onExpired={onExpired} />;
}
const button = (name: string | RegExp) => screen.findByRole("button", { name });
const press = async (name: string | RegExp) => fireEvent.click(await button(name));

it("처음이면 설정만 보여주고 저장해도 접수는 꺼진 채 접수 스위치가 나온다", async () => {
  let saved: VoiceConfig | null = null;
  answers["GET voice"] = () => ({ open: false, voiceVersion: null, config: saved });
  answers["GET voice/summary"] = () => counts(0);
  answers["POST voice"] = (body) => ({ open: false, voiceVersion: "v1", config: (saved = body) });
  render(<Tab />);
  expect(await screen.findByRole("heading", { name: "의견 받기" })).toBeTruthy();
  expect(screen.getByText(/저장만으로는 시작되지 않아요/)).toBeTruthy();
  expect(screen.queryByRole("switch", { name: "의견 접수" })).toBeNull();
  expect(screen.queryByRole("navigation")).toBeNull();
  await press("저장하기");
  const intake = await screen.findByRole<HTMLInputElement>("switch", { name: "의견 접수" });
  expect(intake.checked).toBe(false);
  expect(screen.getByText(/‘의견 접수’를 켜면/)).toBeTruthy();
  expect(asked.some((path) => path.startsWith("POST voice/open"))).toBe(false);
});

it("저장할 수 없는 칸을 알려주고, 고치면 질문 번호를 그대로 둔 채 저장한다", async () => {
  let sent: VoiceConfig | undefined;
  answers["POST voice"] = (body) => ({ open: true, voiceVersion: "v2", config: (sent = body) });
  render(<Tab />);
  await press("받기 설정");
  await press("질문 더하기");
  const fresh = screen.getByLabelText("3번 질문");
  expect(document.activeElement).toBe(fresh);
  await press("저장하기");
  expect(screen.getByRole("alert").textContent).toBe("질문을 적어 주세요.");
  await waitFor(() => expect(document.activeElement).toBe(fresh));
  fireEvent.change(fresh, { target: { value: "계좌 번호" } });
  expect(screen.getByRole("alert").textContent).toContain("물을 수 없어요");
  fireEvent.change(fresh, { target: { value: "바라는 점" } });
  fireEvent.change(screen.getByLabelText("2번 보기"), { target: { value: "점검\n점검" } });
  expect(screen.getByRole("alert").textContent).toContain("2~6개");
  fireEvent.change(screen.getByLabelText("2번 보기"), { target: { value: "점검\n부품 교체\n" } });
  expect(screen.queryByRole("alert")).toBeNull();
  // 다른 메뉴에 다녀와도 고친 내용이 남는다.
  await press("집계");
  await press("받기 설정");
  await press("저장하기");
  await screen.findByText(/저장했어요\. 공개한/);
  expect(sent!.survey.questions.map((q) => q.id)).toEqual(["q1", "q7", "q3"]);
  expect(sent!.survey.questions[1].options).toEqual(["점검", "부품 교체"]);
});

it("서버가 받지 않은 칸 옆에 이유를 보여주고 쓴 내용을 지우지 않는다", async () => {
  answers["POST voice"] = () =>
    error(422, [{ loc: ["body", "review", "prompt"], msg: "Value error" }]);
  render(<Tab />);
  await press("받기 설정");
  const prompt = screen.getByLabelText<HTMLInputElement>("방문자에게 묻는 말");
  fireEvent.change(prompt, { target: { value: "새 질문" } });
  await press("저장하기");
  expect((await screen.findByRole("alert")).textContent).toContain("저장할 수 없는 내용");
  expect(prompt.getAttribute("aria-invalid")).toBe("true");
  expect(prompt.value).toBe("새 질문");
  answers["POST voice"] = () => error(500);
  fireEvent.change(prompt, { target: { value: "다른 질문" } });
  await press("저장하기");
  await screen.findByText(/저장됐는지 확인하지 못했어요/);
  expect(prompt.value).toBe("다른 질문");
});

it("접수를 켜고 끄며, 켤 수 없는 서버와 저장 전이라는 답을 구분한다", async () => {
  let open = false;
  answers["GET voice"] = () => ({ open, voiceVersion: "v1", config });
  answers["POST voice/open"] = (body) => ({ open: (open = body.open) });
  render(<Tab />);
  await press("받기 설정");
  const intake = screen.getByRole<HTMLInputElement>("switch", { name: "의견 접수" });
  fireEvent.click(intake);
  await screen.findByText("의견을 받기 시작했어요.");
  expect(intake.checked).toBe(true);
  fireEvent.click(intake);
  await screen.findByText(/의견 받기를 멈췄어요/);
  expect(intake.checked).toBe(false);
  answers["POST voice/open"] = () => error(409, "VOICE_NOT_CONFIGURED");
  fireEvent.click(intake);
  await screen.findByText("먼저 아래 내용을 저장해 주세요.");
  answers["POST voice/open"] = () => error(503, "Voice is not ready on this server");
  fireEvent.click(intake);
  await screen.findByText(/아직 이 서비스에서 의견 받기를 켤 수 없어요/);
  const tries = asked.filter((path) => path === "POST voice/open").length;
  fireEvent.click(intake);
  expect(asked.filter((path) => path === "POST voice/open")).toHaveLength(tries);
});

it("종류와 상태로 거르고 이전 의견을 겹치지 않게 이어 붙인다", async () => {
  answers["GET voice/entries"] = (_, url) =>
    url.includes("before=b")
      ? { items: [entry("b"), entry("c")], next: null }
      : { items: [entry("a"), entry("b")], next: "b" };
  render(<Tab />);
  await screen.findByText("후기 a");
  await press("이전 의견 더 보기");
  await screen.findByText("후기 c");
  expect(screen.getAllByText(/^후기 [abc]$/)).toHaveLength(3);
  expect(screen.queryByRole("button", { name: "이전 의견 더 보기" })).toBeNull();
  answers["GET voice/entries"] = () => ({ items: [], next: null });
  fireEvent.change(screen.getByLabelText("종류"), { target: { value: "survey" } });
  fireEvent.change(screen.getByLabelText("상태"), { target: { value: "hidden" } });
  await screen.findByText("고른 조건에 맞는 의견이 없어요.");
  expect(asked.at(-1)).toBe("GET voice/entries?kind=survey&moderation=hidden");
});

it("집계에 넣으면 상태와 확인 전 숫자를 바꾸고, 겹쳐 누르면 한 번만 보낸다", async () => {
  let finish!: (value: unknown) => void;
  answers["POST voice/entries/a"] = () => new Promise((done) => (finish = done));
  render(<Tab />);
  const put = await button("집계에 넣기");
  await button("받은 의견 · 확인 전 1");
  fireEvent.click(put);
  fireEvent.click(put);
  await waitFor(() => expect(finish).toBeTruthy());
  answers["GET voice/summary"] = () => counts(0, 1);
  await act(async () => finish(entry("a", { moderation: "approved" })));
  await button("집계에서 빼기");
  expect(screen.getByText("집계에 넣음", { selector: "span" })).toBeTruthy();
  expect(screen.getByText("집계에 넣었어요.")).toBeTruthy();
  await button("받은 의견");
  expect(asked.filter((path) => path === "POST voice/entries/a")).toHaveLength(1);
  // 숨기면 누른 버튼이 사라지므로 같은 의견의 남은 버튼으로 포커스가 간다.
  answers["POST voice/entries/a"] = () => entry("a", { moderation: "hidden" });
  const hide = await button("숨기기");
  hide.focus();
  fireEvent.click(hide);
  const back = await button("확인 전으로 되돌리기");
  await waitFor(() => expect(document.activeElement).toBe(back));
});

it("거절되면 그 의견에만 알리고, 답을 받지 못하면 실패했다고 하지 않고 숫자를 다시 읽는다", async () => {
  answers["GET voice/entries"] = () => ({ items: [entry("a"), entry("b")], next: null });
  answers["POST voice/entries/b"] = () => error(409);
  render(<Tab />);
  await screen.findByText("후기 b");
  fireEvent.click(screen.getAllByRole("button", { name: "집계에 넣기" })[1]);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe("바꾸지 못했어요. 다시 눌러 주세요.");
  expect(alert.closest("li")!.textContent).toContain("후기 b");
  expect(screen.getAllByText("확인 전", { selector: "span" })).toHaveLength(2);
  for (const lose of [() => error(502), () => Promise.reject(new TypeError("lost"))]) {
    answers["POST voice/entries/b"] = lose;
    const reads = asked.filter((path) => path === "GET voice/summary").length;
    fireEvent.click(screen.getAllByRole("button", { name: "집계에 넣기" })[1]);
    await screen.findByText("바뀌었는지 확인하지 못했어요. 다시 눌러 주세요.");
    await waitFor(() => expect(asked.filter((path) => path === "GET voice/summary").length).toBeGreaterThan(reads));
  }
});

it("연락처 안내를 보여주고, 카드에는 창업자가 고른 상태만 적는다", async () => {
  answers["GET voice/entries"] = () => ({ items: [
    entry("a", { refinement: { status: "ready", piiMasked: true } }),
    entry("b", { moderation: "approved", refinement: { status: "needs_review", piiMasked: false } }),
  ], next: null });
  render(<Tab />);
  await screen.findByText(/연락처처럼 보이는 내용이 있어요/);
  expect(screen.getByText(/집계 숫자에는 들어가지 않아요/)).toBeTruthy();
  expect(screen.getByText("집계에 넣음", { selector: "span" })).toBeTruthy();
  expect(screen.getByRole("option", { name: "집계에 넣음" })).toBeTruthy();
  expect(screen.queryByText("집계에 포함", { selector: "span" })).toBeNull();
});

it("집계는 지금 질문 이름으로 숫자만 보여주고, 세지 않은 의견을 따로 말한다", async () => {
  answers["GET voice/summary"] = () => ({
    ...counts(0, 5),
    reviews: { count: 2, averageRating: null, ratingDistribution: { 5: 2 }, tagCounts: { 친절해요: 2, "지운 항목": 1 } },
    surveys: { count: 1, questionCounts: { q1: { 4: 1 }, q7: { 펑크: 1 } } },
  });
  const { container } = render(<Tab />);
  await press("집계");
  await screen.findByRole("heading", { name: "리뷰 2건" });
  expect(screen.getByText(/2건은 이전 설문의 답이거나/)).toBeTruthy();
  expect([...container.querySelectorAll("h3")].map((h) => h.textContent)).toEqual(["맡기기 편했나요?", "어떤 일로 오셨나요?"]);
  const rows = [...container.querySelectorAll(".g-voice-bars")].map((ul) => [...ul.children].map((li) => li.textContent));
  expect(rows[1]).toEqual(["친절해요2", "지운 항목1", "빨라요0"]);
  expect(rows[3]).toEqual(["점검0", "펑크1"]);
  answers["GET voice/summary"] = () => counts(0);
  await press("집계");
  await screen.findByText("아직 집계한 의견이 없어요");
});

it("받은 의견이 없으면 접수 상태에 맞는 할 일을 보여준다", async () => {
  answers["GET voice/summary"] = () => counts(0);
  answers["GET voice/entries"] = () => ({ items: [], next: null });
  const { unmount } = render(<Tab url="https://example.test/" />);
  await button("링크 복사");
  unmount();
  const closed = render(<Tab />);
  await screen.findByText(/페이지를 공개하면/);
  expect(screen.queryByRole("button", { name: "링크 복사" })).toBeNull();
  closed.unmount();
  answers["GET voice"] = () => ({ open: false, voiceVersion: "v1", config });
  render(<Tab />);
  await press("받기 설정 열기");
  expect(screen.getByRole("switch", { name: "의견 접수" })).toBeTruthy();
});

it("불러오지 못하면 다시 시도하고, 이전 의견만 실패하면 보던 의견은 남긴다", async () => {
  const good = answers["GET voice"];
  answers["GET voice"] = () => error(500);
  render(<Tab />);
  await screen.findByText("의견을 불러오지 못했어요");
  answers["GET voice"] = good;
  answers["GET voice/entries"] = (_, url) =>
    url.includes("before") ? error(503) : { items: [entry("a")], next: "a" };
  await press("다시 시도");
  await screen.findByText("후기 a");
  await press("이전 의견 더 보기");
  await screen.findByText(/이전 의견을 불러오지 못했어요/);
  expect(screen.getByText("후기 a")).toBeTruthy();
  expect(screen.getByRole("button", { name: "이전 의견 더 보기" })).toBeTruthy();
});

it("창을 벗어나면 받은 내용을 지우고 다시 확인해야 보여준다", async () => {
  render(<Tab />);
  await screen.findByText("후기 a");
  fireEvent.blur(window);
  expect(screen.queryByText("후기 a")).toBeNull();
  expect(screen.getByText(/개인정보 보호를 위해/)).toBeTruthy();
  await press("새로 확인");
  await screen.findByText("후기 a");
});

it("사이트를 바꾼 뒤 늦게 온 이전 사이트의 의견을 보여주지 않는다", async () => {
  let late!: (value: unknown) => void;
  const onExpired = vi.fn();
  answers["GET voice/entries"] = (_, url) =>
    url.includes("founder-a") ? new Promise((done) => (late = done)) : { items: [entry("새 사이트")], next: null };
  const { rerender } = render(<Tab site="a" onExpired={onExpired} />);
  await waitFor(() => expect(late).toBeTruthy());
  signed = "b";
  rerender(<Tab site="b" onExpired={onExpired} />);
  await screen.findByText("후기 새 사이트");
  await act(async () => late({ items: [entry("이전 사이트")], next: null }));
  expect(screen.queryByText("후기 이전 사이트")).toBeNull();
  expect(screen.getByText("후기 새 사이트")).toBeTruthy();
});

it("이전 사이트에서 늦게 온 로그인 만료로 새 화면을 닫지 않는다", async () => {
  let late!: (value: unknown) => void;
  const onExpired = vi.fn();
  answers["GET voice/summary"] = (_, url) =>
    url.includes("founder-a") ? new Promise((done) => (late = done)) : counts();
  const { rerender } = render(<Tab site="a" onExpired={onExpired} />);
  await waitFor(() => expect(late).toBeTruthy());
  signed = "b";
  rerender(<Tab site="b" onExpired={onExpired} />);
  await screen.findByText("후기 a");
  await act(async () => late(error(401)));
  expect(onExpired).not.toHaveBeenCalled();
});

it("로그인이 풀리면 알리고, 볼 권한이 없거나 쓸 수 없는 서버면 다시 묻지 않는다", async () => {
  const onExpired = vi.fn();
  answers["GET voice/summary"] = () => error(401);
  const expired = render(<Tab onExpired={onExpired} />);
  await waitFor(() => expect(onExpired).toHaveBeenCalledOnce());
  expired.unmount();
  answers["GET voice/summary"] = () => error(403);
  const denied = render(<Tab />);
  await screen.findByText("이 사이트의 의견을 볼 수 없어요");
  denied.unmount();
  answers["GET voice/summary"] = () => error(501, "Voice is unavailable in split DB test mode");
  render(<Tab />);
  await screen.findByText("지금은 의견 받기를 쓸 수 없어요");
  const calls = asked.length;
  await new Promise((done) => setTimeout(done, 50));
  expect(asked).toHaveLength(calls);
  expect(screen.queryByRole("button", { name: "다시 시도" })).toBeNull();
});

it("설정을 읽는 사이에 창을 벗어나면 보겠다고 할 때까지 받은 내용을 읽지 않는다", async () => {
  let ready!: () => void;
  const wait = new Promise<void>((done) => (ready = done));
  answers["GET voice"] = () => wait.then(() => ({ open: true, voiceVersion: "v1", config }));
  render(<Tab />);
  await waitFor(() => expect(asked).toContain("GET voice"));
  fireEvent.blur(window);
  await act(async () => ready());
  await button("새로 확인");
  expect(asked.some((path) => path.startsWith("GET voice/entries"))).toBe(false);
  await press("새로 확인");
  await screen.findByText("후기 a");
});

it("다른 탭에서 계정을 바꾸면 이전 사이트의 의견과 설정을 지우고 더 읽지 않는다", async () => {
  render(<Tab />);
  await screen.findByText("후기 a");
  signed = "b";
  asked = [];
  await press("새로 확인");
  await screen.findByText("이 사이트의 의견을 볼 수 없어요");
  expect(screen.queryByText("후기 a")).toBeNull();
  expect(screen.queryByRole("navigation")).toBeNull();
  expect(asked.filter((path) => path !== "GET auth/me")).toEqual([]);
  cleanup();
  // 받기 설정을 보다가 돌아왔을 때도 같다.
  signed = "a";
  render(<Tab />);
  await press("받기 설정");
  fireEvent.blur(window);
  signed = "b";
  fireEvent.focus(window);
  await screen.findByText("이 사이트의 의견을 볼 수 없어요");
  expect(screen.queryByLabelText("방문자에게 묻는 말")).toBeNull();
});

it("의견을 바꾸다 권한이 없다는 답을 받으면 받은 내용을 지운다", async () => {
  answers["POST voice/entries/a"] = () => error(403);
  render(<Tab />);
  await press("집계에 넣기");
  await screen.findByText("이 사이트의 의견을 볼 수 없어요");
  expect(screen.queryByText("후기 a")).toBeNull();
});

it("저장하는 중에 다른 메뉴에 다녀와 더 고쳐도 지우지 않고, 저장이 겹치지 않는다", async () => {
  let finish!: () => void;
  answers["POST voice"] = (body) =>
    new Promise((done) => (finish = () => done({ open: true, voiceVersion: "v2", config: body })));
  render(<Tab />);
  await press("받기 설정");
  const ask = () => screen.getByLabelText<HTMLInputElement>("방문자에게 묻는 말");
  fireEvent.change(ask(), { target: { value: "가" } });
  await press("저장하기");
  await press("집계");
  await press("받기 설정");
  fireEvent.change(ask(), { target: { value: "나" } });
  fireEvent.click(screen.getByText(/^저장( 중…|하기)$/));
  await waitFor(() => expect(finish).toBeTruthy());
  expect(asked.filter((path) => path === "POST voice")).toHaveLength(1);
  await act(async () => finish());
  await button("저장하기");
  expect(ask().value).toBe("나");
});

it("저장하는 중에 탭을 떠났다 돌아와도 저장이 끝난 내용으로 이어진다", async () => {
  let finish!: () => void, saved = config;
  answers["GET voice"] = () => ({ open: true, voiceVersion: "v1", config: saved });
  answers["POST voice"] = (body) =>
    new Promise((done) => (finish = () => done({ open: true, voiceVersion: "v2", config: (saved = body) })));
  function Studio() {
    const [draft, setDraft] = useState<VoiceDraft>(), [on, show] = useState(true);
    return <>
      <button onClick={() => show(!on)}>탭</button>
      {on && <Voice founder={founderOf("a")} draft={draft} onDraft={setDraft} onExpired={() => {}} />}
    </>;
  }
  render(<Studio />);
  await press("받기 설정");
  fireEvent.change(screen.getByLabelText("방문자에게 묻는 말"), { target: { value: "가" } });
  await press("저장하기");
  await waitFor(() => expect(finish).toBeTruthy());
  await press("탭");
  await press("탭");
  // 저장이 끝나기 전에는 설정을 열지 않아 저장이 겹치지 않는다.
  expect(screen.queryByRole("button", { name: "받기 설정" })).toBeNull();
  await act(async () => finish());
  await press("받기 설정");
  expect(screen.getByLabelText<HTMLInputElement>("방문자에게 묻는 말").value).toBe("가");
  expect(screen.queryByText(/아직 저장하지 않은 내용/)).toBeNull();
});

it("질문을 바꿔 저장하면 새로 센 숫자가 올 때까지 이전 숫자를 보여주지 않는다", async () => {
  let saved = config;
  const old = { ...counts(0, 1), surveys: { count: 1, questionCounts: { q1: { 4: 1 }, q7: {} } } };
  answers["GET voice"] = () => ({ open: true, voiceVersion: "v1", config: saved });
  answers["GET voice/summary"] = () => old;
  answers["POST voice"] = (body) => ({ open: true, voiceVersion: "v2", config: (saved = body) });
  render(<Tab />);
  await press("집계");
  await screen.findByRole("heading", { name: "맡기기 편했나요?" });
  await press("받기 설정");
  fireEvent.change(screen.getByLabelText("1번 질문"), { target: { value: "또 오고 싶나요?" } });
  let counted!: () => void;
  answers["GET voice/summary"] = () => new Promise((done) => (counted = () => done(counts(0, 1))));
  await press("저장하기");
  await screen.findByText(/^저장했어요/);
  await press("집계");
  expect(screen.queryByRole("heading", { name: "또 오고 싶나요?" })).toBeNull();
  await waitFor(() => expect(counted).toBeTruthy());
  expect(screen.getByText("집계를 불러오고 있어요.")).toBeTruthy();
});

it("비어 있던 목록은 ‘받은 의견’이나 ‘새로 확인’을 누르면 다시 읽는다", async () => {
  answers["GET voice/entries"] = () => ({ items: [], next: null });
  render(<Tab />);
  await screen.findByText("방문자가 남긴 의견을 여기서 봐요");
  const reads = () => asked.filter((path) => path === "GET voice/entries").length;
  expect(reads()).toBe(1);
  await press("새로 확인");
  await waitFor(() => expect(reads()).toBe(2));
  await screen.findByText("방문자가 남긴 의견을 여기서 봐요");
  answers["GET voice/entries"] = () => ({ items: [entry("a")], next: null });
  await press(/^받은 의견/);
  await screen.findByText("후기 a");
});

it("이어 읽을 자리가 사라졌으면 처음부터 다시 읽는다", async () => {
  let first = { items: [entry("a")], next: "a" as string | null };
  answers["GET voice/entries"] = (_, url) => (url.includes("before") ? error(404) : first);
  render(<Tab />);
  await screen.findByText("후기 a");
  first = { items: [entry("b")], next: null };
  await press("이전 의견 더 보기");
  await screen.findByText("후기 b");
  expect(screen.queryByText("후기 a")).toBeNull();
  expect(asked.filter((path) => path.includes("before"))).toHaveLength(1);
});

it("그림 글자도 서버처럼 한 글자로 센다", async () => {
  let sent: VoiceConfig | undefined;
  answers["POST voice"] = (body) => ({ open: true, voiceVersion: "v2", config: (sent = body) });
  render(<Tab />);
  await press("받기 설정");
  fireEvent.change(screen.getByLabelText(/좋았던 점/), { target: { value: "😀".repeat(30) } });
  await press("저장하기");
  await waitFor(() => expect(sent?.review.tags).toEqual(["😀".repeat(30)]));
});
