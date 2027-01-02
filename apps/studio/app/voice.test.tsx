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
const counts = (pending = 1, approved = 0) => ({
  releaseId: null, voiceVersion: null, surveyVersion: "s",
  approvedCount: approved, pendingCount: pending, hiddenCount: 0,
  reviews: { count: 0, averageRating: null, ratingDistribution: {}, tagCounts: {} },
  surveys: { count: 0, questionCounts: {} },
});
const error = (status: number, detail: unknown = "") => Response.json({ detail }, { status });

// 요청을 "GET voice/summary"처럼 적고, 시험이 정한 답을 준다.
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
  await press("저장하기");
  await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("2번 보기")));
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
  await screen.findByText("아직 집계에 넣은 의견이 없어요");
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

it("그림 글자도 서버처럼 한 글자로 센다", async () => {
  let sent: VoiceConfig | undefined;
  answers["POST voice"] = (body) => ({ open: true, voiceVersion: "v2", config: (sent = body) });
  render(<Tab />);
  await press("받기 설정");
  fireEvent.change(screen.getByLabelText(/해당하는 점/), { target: { value: "😀".repeat(30) } });
  await press("저장하기");
  await waitFor(() => expect(sent?.review.tags).toEqual(["😀".repeat(30)]));
});

it("집계에 넣은 의견이 없으면 접수 상태에 맞는 할 일 하나를 보여준다", async () => {
  answers["GET voice/summary"] = () => counts(0);
  const live = render(<Tab url="https://example.test/" />);
  await button("링크 복사");
  live.unmount();
  const unpublished = render(<Tab />);
  await screen.findByText(/페이지를 공개하면/);
  expect(screen.queryByRole("button", { name: "링크 복사" })).toBeNull();
  unpublished.unmount();
  answers["GET voice/summary"] = () => counts(2);
  const waiting = render(<Tab url="https://example.test/" />);
  await screen.findByText("아직 집계에 넣은 의견이 없어요");
  expect(screen.queryByRole("button", { name: "링크 복사" })).toBeNull();
  waiting.unmount();
  answers["GET voice"] = () => ({ open: false, voiceVersion: "v1", config });
  render(<Tab />);
  await press("받기 설정 열기");
  expect(screen.getByRole("switch", { name: "의견 접수" })).toBeTruthy();
});

it("‘집계’와 ‘새로 확인’을 누르면 숫자를 다시 읽고, 실패하면 옛 숫자를 남기지 않는다", async () => {
  const good = answers["GET voice"];
  answers["GET voice"] = () => error(500);
  render(<Tab />);
  await screen.findByText("의견을 불러오지 못했어요");
  answers["GET voice"] = good;
  await press("다시 시도");
  await screen.findByText("1건");
  answers["GET voice/summary"] = () => counts(2);
  await press("새로 확인");
  await screen.findByText("2건");
  answers["GET voice/summary"] = () => counts(3);
  await press("집계");
  await screen.findByText("3건");
  await button("새로 확인");
  answers["GET voice/summary"] = () => error(500);
  await press("새로 확인");
  await screen.findByText("의견을 불러오지 못했어요");
  expect(screen.queryByText("3건")).toBeNull();
  expect(await button("받기 설정")).toBeTruthy();
});

it("사이트를 바꾼 뒤 늦게 온 이전 사이트의 숫자와 로그인 만료를 버린다", async () => {
  const onExpired = vi.fn();
  for (const answer of [counts(7), error(401)]) {
    let late!: (value: unknown) => void;
    signed = "a";
    answers["GET voice/summary"] = (_, url) =>
      url.includes("founder-a") ? new Promise((done) => (late = done)) : counts(1);
    const { rerender, unmount } = render(<Tab site="a" onExpired={onExpired} />);
    await waitFor(() => expect(late).toBeTruthy());
    signed = "b";
    rerender(<Tab site="b" onExpired={onExpired} />);
    await screen.findByText("1건");
    await act(async () => late(answer));
    expect(screen.queryByText("7건")).toBeNull();
    expect(screen.getByText("1건")).toBeTruthy();
    unmount();
  }
  expect(onExpired).not.toHaveBeenCalled();
});

it("다른 탭에서 계정을 바꾸면 이전 사이트의 설정과 숫자를 지우고 저장하지 않는다", async () => {
  const shown = render(<Tab />);
  await press("받기 설정");
  signed = "b";
  fireEvent.focus(window);
  await screen.findByText("이 사이트의 의견을 볼 수 없어요");
  expect(screen.queryByLabelText("방문자에게 묻는 말")).toBeNull();
  expect(screen.queryByRole("navigation")).toBeNull();
  shown.unmount();
  for (const change of ["저장하기", "의견 접수"]) {
    signed = "a";
    const { unmount } = render(<Tab />);
    await press("받기 설정");
    fireEvent.change(screen.getByLabelText("방문자에게 묻는 말"), { target: { value: "가" } });
    signed = "b";
    asked = [];
    fireEvent.click(screen.getByRole(change === "저장하기" ? "button" : "switch", { name: change }));
    await screen.findByText("이 사이트의 의견을 볼 수 없어요");
    expect(asked).toEqual(["GET auth/me"]);
    unmount();
  }
});

it("돌아왔을 때 누구인지 확인하지 못하면 설정을 감추고, 쓰던 내용은 남긴다", async () => {
  render(<Tab />);
  await press("받기 설정");
  fireEvent.change(screen.getByLabelText("방문자에게 묻는 말"), { target: { value: "가" } });
  const known = answers["GET auth/me"];
  answers["GET auth/me"] = () => error(500);
  fireEvent.focus(window);
  await screen.findByText("의견을 불러오지 못했어요");
  expect(screen.queryByLabelText("방문자에게 묻는 말")).toBeNull();
  answers["GET auth/me"] = known;
  await press("다시 시도");
  expect((await screen.findByLabelText<HTMLInputElement>("방문자에게 묻는 말")).value).toBe("가");
});

it("고쳤다가 되돌리면 다른 창에서 저장한 새 내용을 보여준다", async () => {
  render(<Tab />);
  await press("받기 설정");
  const ask = () => screen.getByLabelText<HTMLInputElement>("방문자에게 묻는 말");
  fireEvent.change(ask(), { target: { value: "가" } });
  fireEvent.change(ask(), { target: { value: config.review.prompt } });
  answers["GET voice"] = () =>
    ({ open: true, voiceVersion: "v2", config: { ...config, review: { ...config.review, prompt: "새 질문" } } });
  fireEvent.focus(window);
  await waitFor(() => expect(ask().value).toBe("새 질문"));
});

it("응답이 끊긴 접수 전환은 집계를 읽지 못해도 서버의 지금 상태를 보여준다", async () => {
  let open = false;
  answers["GET voice"] = () => ({ open, voiceVersion: "v1", config });
  answers["POST voice/open"] = () => ((open = true), error(504));
  render(<Tab />);
  await press("받기 설정");
  answers["GET voice/summary"] = () => error(500);
  const intake = screen.getByRole<HTMLInputElement>("switch", { name: "의견 접수" });
  fireEvent.click(intake);
  await waitFor(() => expect(intake.checked).toBe(true));
});

it("어느 요청이든 권한이 없다는 답이면 화면을 비운다", async () => {
  const denied = "이 사이트의 의견을 볼 수 없어요";
  answers["POST voice"] = answers["POST voice/open"] = () => error(403);
  for (const change of ["저장하기", "의견 접수"]) {
    const { unmount } = render(<Tab />);
    await press("받기 설정");
    fireEvent.change(screen.getByLabelText("방문자에게 묻는 말"), { target: { value: "가" } });
    fireEvent.click(screen.getByRole(change === "저장하기" ? "button" : "switch", { name: change }));
    await screen.findByText(denied);
    expect(screen.queryByLabelText("방문자에게 묻는 말")).toBeNull();
    unmount();
  }
  answers["GET voice/summary"] = () => error(403);
  render(<Tab />);
  await screen.findByText(denied);
  expect(screen.queryByRole("button", { name: "다시 시도" })).toBeNull();
});

it("로그인이 풀리면 알리고, 쓸 수 없는 서버면 다시 묻지 않는다", async () => {
  const onExpired = vi.fn();
  answers["GET voice/summary"] = () => error(401);
  const expired = render(<Tab onExpired={onExpired} />);
  await waitFor(() => expect(onExpired).toHaveBeenCalledOnce());
  expired.unmount();
  const signedIn = answers["GET auth/me"];
  answers["GET auth/me"] = () => ({ userId: null });
  const out = render(<Tab onExpired={onExpired} />);
  await waitFor(() => expect(onExpired).toHaveBeenCalledTimes(2));
  out.unmount();
  answers["GET auth/me"] = signedIn;
  answers["GET voice/summary"] = () => error(501, "Voice is unavailable in split DB test mode");
  render(<Tab />);
  await screen.findByText("지금은 의견 받기를 쓸 수 없어요");
  const calls = asked.length;
  await new Promise((done) => setTimeout(done, 50));
  expect(asked).toHaveLength(calls);
  expect(screen.queryByRole("button", { name: "다시 시도" })).toBeNull();
});
