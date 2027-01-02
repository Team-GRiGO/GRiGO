// @vitest-environment jsdom
import React from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import demo from "../../../fixtures/demo.json";
import Page from "./page";
import { TAB } from "./tab";

// 새로고침 직후에 만나는 세 가지를 함께 본다.
// 되살릴 요청(#213), 서버의 초안 확인(#172), 저장하지 못한 편집(#241)
const scrollTo = HTMLElement.prototype.scrollTo;
type Sent = { path: string; body: unknown; key: string | null };
let sent: Sent[], draftStatus: number, saveStatus: number;
// 시험마다 바꾸는 응답. 없으면 아래의 기본 응답을 쓴다.
let reply: (path: string, method: string) => Promise<Response> | undefined;
const ok = { jobId: "old", revision: 1, spec: demo.a.spec };
const creations = () => sent.filter((s) => /\/(questions|generations)$/.test(s.path));
const saves = () => sent.filter((s) => s.path.endsWith("/draft"));

beforeEach(() => {
  sent = [];
  draftStatus = 404;
  saveStatus = 200;
  reply = () => undefined;
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
  vi.stubGlobal("React", React);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  HTMLElement.prototype.scrollTo = vi.fn();
  history.replaceState(null, "", "/#make");
  sessionStorage.setItem(TAB.user, "owner");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = new URL(url).pathname;
      if (init?.method === "POST")
        sent.push({
          path,
          body: typeof init.body === "string" ? JSON.parse(init.body) : init.body,
          key: new Headers(init.headers).get("idempotency-key"),
        });
      const own = reply(path, init?.method ?? "GET");
      if (own) return own;
      if (path.endsWith("/auth/me"))
        return Response.json({ userId: "owner", siteId: "founder-a", name: "테스트" });
      if (path.endsWith("/draft")) {
        if (init?.method === "POST")
          return saveStatus === 200
            ? Response.json({ ...JSON.parse(init.body as string), version: 2 })
            : Response.json({}, { status: saveStatus });
        return draftStatus === 200
          ? Response.json({ ...ok, version: 1 })
          : Response.json({}, { status: draftStatus });
      }
      if (path.endsWith("/files"))
        return Response.json({ fileId: "file-1", name: "a.txt", kind: "text", size: 1 });
      if (path.endsWith("/questions")) return Response.json({ questions: [] });
      // 접수 응답은 오지 않는다.
      if (path.endsWith("/generations")) return new Promise<Response>(() => {});
      if (path.endsWith("/releases")) return Response.json([]);
      if (path.endsWith("/publication"))
        return Response.json({ status: "never", reopenUntil: null });
      if (path.endsWith("/pages"))
        return Response.json({ version: 0, pages: [], changed: false });
      if (path.endsWith("/collect")) return Response.json({ collect: false });
      return Response.json({}, { status: 404 });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  HTMLElement.prototype.scrollTo = scrollTo;
  sessionStorage.clear();
  history.replaceState(null, "", "/");
});

const input = () =>
  screen.findByLabelText("바꾸고 싶은 점") as Promise<HTMLTextAreaElement>;
const keptAsk = () => JSON.parse(sessionStorage.getItem(TAB.ask) || "null");

it("첨부가 있던 요청은 새로고침 뒤 첨부 없는 본문에 이전 키를 쓰지 않는다", async () => {
  const { container, unmount } = render(<Page />);
  const box = await input();
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [new File(["A"], "a.txt")] },
  });
  fireEvent.change(box, { target: { value: "카페 사이트" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(creations()).toHaveLength(1));
  expect(creations()[0].body).toEqual({ prompt: "카페 사이트", fileIds: ["file-1"], version: 0 });
  expect(keptAsk()).toEqual({ text: "카페 사이트", asked: false });

  unmount();
  render(<Page />);
  const again = await input();
  await waitFor(() => expect(again.value).toBe("카페 사이트"));
  expect(creations()).toHaveLength(1);
  fireEvent.keyDown(again, { key: "Enter" });
  await waitFor(() => expect(creations()).toHaveLength(3));
  const last = creations()[2];
  expect(last.path).toMatch(/\/generations$/);
  expect(last.body).toEqual({ prompt: "카페 사이트", asked: true, version: 0 });
  expect(last.key).toBeTruthy();
  expect(last.key).not.toBe(creations()[0].key);
});

it("초안을 확인하지 못하면 되살릴 요청을 남긴 채 막고, 다시 시도하면 초안과 함께 돌려놓는다", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const ask = { text: "카페 사이트", asked: true, key: "key-1" };
  sessionStorage.setItem(TAB.ask, JSON.stringify(ask));
  draftStatus = 503;
  render(<Page />);
  await vi.advanceTimersByTimeAsync(40_000);
  const retry = await screen.findByRole("button", { name: "다시 시도" });
  expect(screen.queryByLabelText("바꾸고 싶은 점")).toBeNull();
  expect(keptAsk()).toEqual(ask);
  draftStatus = 200;
  fireEvent.click(retry);
  await vi.advanceTimersByTimeAsync(1_000);
  const box = await input();
  expect(box.value).toBe("카페 사이트");
  expect(JSON.parse(sessionStorage.getItem(TAB.draft)!).jobId).toBe("old");
  await vi.advanceTimersByTimeAsync(5_000);
  expect(creations()).toEqual([]);
});

it("저장하지 못한 편집과 답하던 질문이 함께 남으면 둘 다 살리고 저장만 다시 보낸다", async () => {
  const ask = {
    text: "카페 사이트",
    list: [{ id: "q1", label: "대상", text: "누가 오나요?", options: ["직장인"], type: "text" }],
    at: 0,
    answers: [""],
    input: "퇴근한",
  };
  sessionStorage.setItem(TAB.ask, JSON.stringify(ask));
  sessionStorage.setItem(TAB.draft, JSON.stringify({ ...ok, prompt: "이전 요청" }));
  sessionStorage.setItem(TAB.version, "1");
  sessionStorage.setItem(TAB.unsaved, "old");
  saveStatus = 503;
  // 이 탭에 초안이 있으면 서버 확인을 기다리지 않는다.
  draftStatus = 503;
  render(<Page />);
  const box = (await screen.findByLabelText("대상 답")) as HTMLTextAreaElement;
  expect(box.value).toBe("퇴근한");
  const closing = new Event("beforeunload", { cancelable: true });
  dispatchEvent(closing);
  expect(closing.defaultPrevented).toBe(true);
  await waitFor(() => expect(saves()).toHaveLength(1));
  expect(saves()[0].body).toMatchObject({ jobId: "old", version: 1 });
  expect(sessionStorage.getItem(TAB.unsaved)).toBe("old");
  expect(keptAsk()).toEqual(ask);
  expect(creations()).toEqual([]);
});

const QUESTION = {
  id: "q1",
  label: "대상",
  text: "누가 오나요?",
  options: ["직장인"],
  type: "text",
};
const generations = () => sent.filter((s) => s.path.endsWith("/generations"));
const answerLater = () => {
  let answer!: (r: Response) => void, cut!: () => void;
  const wait = new Promise<Response>((done, fail) => {
    answer = done;
    cut = () => fail(new TypeError("NetworkError"));
  });
  return { wait, answer, cut };
};
const pause = (ms: number) => act(() => new Promise<void>((done) => setTimeout(done, ms)));
// 새로고침이 시작됐다. Firefox와 WebKit은 이 뒤에 요청을 끊고도 새 문서가 올 때까지 이전 화면을 계속 실행한다.
const leave = () => dispatchEvent(new Event("beforeunload", { cancelable: true }));
const withDraft = (draft: object = ok) => {
  sessionStorage.setItem(TAB.draft, JSON.stringify({ ...draft, prompt: "이전 요청" }));
  sessionStorage.setItem(TAB.version, "1");
  sessionStorage.setItem(TAB.job, "old");
};
async function sendNew(text: string, previous: boolean) {
  if (previous) await waitFor(() => expect(sessionStorage.getItem(TAB.draft)).toBeTruthy());
  location.hash = "";
  dispatchEvent(new Event("hashchange"));
  const box = await screen.findByLabelText("어떤 홈페이지를 만들고 싶으세요?");
  await waitFor(() =>
    expect((screen.getByRole("button", { name: "보내기" }) as HTMLButtonElement).disabled).toBe(false),
  );
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: "Enter" });
  if (previous) confirmNew();
  dispatchEvent(new Event("hashchange"));
}
const confirmNew = () =>
  fireEvent.click(
    [...document.querySelectorAll("dialog[open] button")].find((b) => b.textContent === "새로 만들기")!,
  );
// 이전 초안의 작업을 확인하는 응답
const oldJob = (more: object = {}) => Response.json({ ...ok, status: "succeeded", ...more });

for (const previous of [false, true]) {
  const name = previous ? "이전 초안이 있을 때" : "이전 초안이 없을 때";
  it(`떠나는 중 · 질문을 찾던 요청이 끊겨도 만들기를 보내지 않고 요청을 남긴다 (${name})`, async () => {
    const asking = answerLater();
    if (previous) withDraft();
    reply = (path) =>
      path.endsWith("/questions")
        ? asking.wait
        : path.endsWith("/generations/old")
          ? Promise.resolve(oldJob())
          : undefined;
    render(<Page />);
    await input();
    await pause(100);
    await sendNew("카페 사이트", previous);
    await waitFor(() => expect(creations()).toHaveLength(1));
    leave();
    asking.cut();
    await pause(200);
    expect(generations()).toEqual([]);
    expect(keptAsk()).toEqual({ text: "카페 사이트" });
  });
  it(`떠나는 중 · 접수를 기다리던 요청이 끊겨도 요청과 키를 남긴다 (${name})`, async () => {
    const starting = answerLater();
    if (previous) withDraft();
    reply = (path) =>
      path.endsWith("/generations")
        ? starting.wait
        : path.endsWith("/generations/old")
          ? Promise.resolve(oldJob())
          : undefined;
    render(<Page />);
    await input();
    await pause(100);
    await sendNew("카페 사이트", previous);
    await waitFor(() => expect(generations()).toHaveLength(1));
    leave();
    starting.cut();
    await pause(200);
    expect(keptAsk()).toEqual({
      text: "카페 사이트",
      asked: true,
      key: generations()[0].key,
      version: (generations()[0].body as { version: number }).version,
    });
    expect(generations()).toHaveLength(1);
  });
}

it("떠나는 중 · 만들기 전의 저장이 끊기면 만들기를 보내지 않고 요청을 남긴다", async () => {
  const saving = answerLater();
  withDraft();
  sessionStorage.setItem(TAB.unsaved, "old");
  reply = (path, method) =>
    path.endsWith("/draft") && method === "POST"
      ? saving.wait
      : path.endsWith("/generations/old")
        ? Promise.resolve(oldJob())
        : undefined;
  render(<Page />);
  await input();
  await pause(100);
  await sendNew("카페 사이트", true);
  await waitFor(() => expect(saves()).toHaveLength(1));
  await waitFor(() => expect(keptAsk()).toEqual({ text: "카페 사이트", asked: true }));
  leave();
  saving.cut();
  await pause(200);
  expect(generations()).toEqual([]);
  expect(keptAsk()).toEqual({ text: "카페 사이트", asked: true });
});

it("닫기 확인에서 머무르면 · 응답이 오면 그대로 만들고, 정말 끊기면 같은 키로 다시 보낸다", async () => {
  const asking = answerLater(),
    starting = answerLater();
  reply = (path) =>
    path.endsWith("/questions") ? asking.wait : path.endsWith("/generations") ? starting.wait : undefined;
  render(<Page />);
  const box = await input();
  fireEvent.change(box, { target: { value: "카페 사이트" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(creations()).toHaveLength(1));
  leave();
  asking.answer(Response.json({ questions: [] }));
  await waitFor(() => expect(generations()).toHaveLength(1));
  starting.cut();
  await waitFor(() => expect(box.value).toBe("카페 사이트"));
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(generations()).toHaveLength(2));
  expect(generations()[1]).toEqual(generations()[0]);
});

it("닫기 확인에서 머무르면 · 서버가 거절한 요청은 남기지 않는다", async () => {
  const starting = answerLater();
  reply = (path) => (path.endsWith("/generations") ? starting.wait : undefined);
  render(<Page />);
  const box = await input();
  fireEvent.change(box, { target: { value: "카페 사이트" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(generations()).toHaveLength(1));
  leave();
  starting.answer(Response.json({}, { status: 429 }));
  await waitFor(() => expect(box.value).toBe("카페 사이트"));
  expect(keptAsk()).toBeNull();
});

it("다시 로그인 · 이전 초안이 없으면 첫 화면 입력창에 요청을 돌려놓고, 보내면 한 번만 만든다", async () => {
  history.replaceState(null, "", "/");
  sessionStorage.setItem(TAB.ask, JSON.stringify({ text: "카페 사이트", asked: true }));
  render(<Page />);
  const box = (await screen.findByLabelText("어떤 홈페이지를 만들고 싶으세요?")) as HTMLTextAreaElement;
  await waitFor(() => expect(box.value).toBe("카페 사이트"));
  await pause(200);
  expect(creations()).toEqual([]);
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(generations()).toHaveLength(1));
  expect(creations()).toHaveLength(1);
  expect(generations()[0].body).toEqual({ prompt: "카페 사이트", asked: true, version: 0 });
});

it("다시 로그인 · 확인하는 동안 첫 화면에 쓴 글은 덮지 않는다", async () => {
  const checking = answerLater();
  history.replaceState(null, "", "/");
  sessionStorage.setItem(TAB.ask, JSON.stringify({ text: "카페 사이트", asked: true }));
  reply = (path) => (path.endsWith("/draft") ? checking.wait : undefined);
  render(<Page />);
  const box = (await screen.findByLabelText("어떤 홈페이지를 만들고 싶으세요?")) as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: "꽃집 사이트" } });
  checking.answer(Response.json({}, { status: 404 }));
  await pause(200);
  expect(box.value).toBe("꽃집 사이트");
});

it("다시 로그인 · 다른 계정이면 첫 화면 입력창에 돌려놓지 않는다", async () => {
  history.replaceState(null, "", "/");
  sessionStorage.setItem(TAB.user, "other");
  sessionStorage.setItem(TAB.ask, JSON.stringify({ text: "카페 사이트", asked: true }));
  render(<Page />);
  const box = (await screen.findByLabelText("어떤 홈페이지를 만들고 싶으세요?")) as HTMLTextAreaElement;
  await pause(300);
  expect(box.value).toBe("");
  expect(keptAsk()).toBeNull();
});

const asked = { text: "카페 사이트", list: [QUESTION], at: 0, answers: [""], input: "퇴근한" };
const other = structuredClone(demo.a.spec);
other.blocks[0].text = "다른 창 제목";
for (const pick of ["이 창에서 고친 내용 쓰기", "공개된 내용 쓰기"])
  it(`답하는 중 다른 창이 공개하면 새로고침할 때 고르게 하고 질문과 답을 되살린다 (${pick})`, async () => {
    withDraft();
    sessionStorage.setItem(TAB.ask, JSON.stringify(asked));
    reply = (path) =>
      path.endsWith("/generations/old")
        ? Promise.resolve(oldJob({ conflict: { releaseId: "r2", jobId: "live" } }))
        : path.endsWith("/generations/live")
          ? Promise.resolve(Response.json({ jobId: "live", revision: 1, status: "succeeded", spec: other }))
          : undefined;
    const { unmount } = render(<Page />);
    fireEvent.click(await screen.findByRole("button", { name: pick }));
    for (let i = 0; i < 2; i++) {
      const box = (await screen.findByLabelText("대상 답")) as HTMLTextAreaElement;
      expect(box.value).toBe("퇴근한");
      expect(screen.queryByText(/어떤 내용으로 이어서 고칠지/)).toBeNull();
      expect(keptAsk()).toEqual(asked);
      expect(JSON.parse(sessionStorage.getItem(TAB.draft)!).jobId).toBe(
        pick === "공개된 내용 쓰기" ? "live" : "old",
      );
      // 고른 뒤 또 새로고침해도 다시 고르게 하지 않는다.
      if (!i) {
        unmount();
        render(<Page />);
      }
    }
    expect(creations()).toEqual([]);
  });

// 공개하면 같은 작업의 번호(revision)만 오른다. 옛 번호로 저장하면 서버가 409로 거절한다.
const edited = structuredClone(demo.a.spec);
edited.blocks[0].text = "공개한 뒤 고친 제목";
for (const [name, mine, shipped] of [
  ["다른 창이 같은 내용을 공개했을 때", demo.a.spec, false],
  ["이 탭의 공개가 끝났지만 답을 못 받았을 때", edited, true],
] as const)
  it(`답하는 중 새로고침하면 이전 초안을 공개된 번호로 이어 저장한다 (${name})`, async () => {
    withDraft({ ...ok, spec: mine });
    if (shipped) sessionStorage.setItem(TAB.sent, JSON.stringify([ok]));
    sessionStorage.setItem(TAB.fresh, "1");
    sessionStorage.setItem(TAB.ask, JSON.stringify(asked));
    draftStatus = 200;
    reply = (path, method) => {
      if (path.endsWith("/generations/old")) return Promise.resolve(oldJob({ revision: 2 }));
      if (path.endsWith("/draft") && method === "POST" && (saves().at(-1)!.body as { revision: number }).revision !== 2)
        return Promise.resolve(Response.json({ detail: "invalid job or revision" }, { status: 409 }));
    };
    const { unmount } = render(<Page />);
    for (let i = 0; i < 2; i++) {
      const box = (await screen.findByLabelText("대상 답")) as HTMLTextAreaElement;
      expect(box.value).toBe("퇴근한");
      await waitFor(() => expect(saves()).toHaveLength(i + 1), { timeout: 3000 });
      expect(saves()[i].body).toMatchObject({ jobId: "old", revision: 2, spec: mine });
      await pause(100);
      expect(screen.queryByText(/다른 창에서/)).toBeNull();
      expect(keptAsk()).toEqual(asked);
      expect(JSON.parse(sessionStorage.getItem(TAB.draft)!)).toMatchObject({
        revision: 2, spec: mine, prompt: "이전 요청",
      });
      if (shipped) expect(sessionStorage.getItem(TAB.fresh)).toBeNull();
      if (!i) {
        unmount();
        render(<Page />);
      }
    }
    expect(creations()).toEqual([]);
  });

it("답하는 중 다른 창의 내용을 새로 불러오면 또 새로고침해도 옛 초안으로 덮지 않는다", async () => {
  withDraft();
  sessionStorage.setItem(TAB.ask, JSON.stringify(asked));
  // 다른 창이 먼저 저장해 서버의 초안은 2번이다.
  const server = { ...ok, spec: other, version: 2 };
  reply = (path, method) => {
    if (path.endsWith("/generations/old")) return Promise.resolve(oldJob());
    if (!path.endsWith("/draft")) return;
    if (method !== "POST") return Promise.resolve(Response.json(server));
    const body = saves().at(-1)!.body as { version: number };
    return Promise.resolve(
      body.version === server.version
        ? Response.json({ ...body, version: 3 })
        : Response.json({ detail: "draft changed elsewhere" }, { status: 409 }),
    );
  };
  const { unmount } = render(<Page />);
  fireEvent.click(await screen.findByRole("button", { name: "새로 불러오기" }, { timeout: 3000 }));
  await waitFor(() => expect(sessionStorage.getItem(TAB.version)).toBe("2"));
  await pause(100);
  const before = saves().length;
  unmount();
  render(<Page />);
  const box = (await screen.findByLabelText("대상 답")) as HTMLTextAreaElement;
  expect(box.value).toBe("퇴근한");
  await pause(1500);
  for (const { body } of saves().slice(before)) expect(body).toMatchObject({ spec: other });
  expect(JSON.parse(sessionStorage.getItem(TAB.draft)!)).toMatchObject({ spec: other, prompt: "이전 요청" });
  expect(keptAsk()).toEqual(asked);
});

it("남겨 둔 요청은 그 뒤에 보낸 고치기보다 먼저 되살아나지 않는다", async () => {
  withDraft();
  const starting = answerLater();
  reply = (path) => {
    if (path.endsWith("/generations/old/edits"))
      return Promise.resolve(Response.json({ jobId: "fix", revision: 1, status: "running" }));
    if (path.endsWith("/generations/fix"))
      return Promise.resolve(Response.json({ jobId: "fix", revision: 1, status: "running" }));
    if (path.endsWith("/generations/old")) return Promise.resolve(oldJob());
    return path.endsWith("/generations") ? starting.wait : undefined;
  };
  const { unmount } = render(<Page />);
  await sendNew("카페 사이트", true);
  await waitFor(() => expect(generations()).toHaveLength(1));
  leave();
  starting.cut();
  const box = await input();
  await waitFor(() => expect(box.value).toBe("카페 사이트"));
  expect(keptAsk()).not.toBeNull();
  fireEvent.change(box, { target: { value: "제목을 짧게 줄여줘" } });
  fireEvent.keyDown(box, { key: "Enter" });
  fireEvent.click(screen.getByRole("button", { name: "지금 사이트 고치기" }));
  await waitFor(() => expect(sessionStorage.getItem(TAB.fix)).toBeTruthy());
  unmount();
  render(<Page />);
  await screen.findByText("제목을 짧게 줄여줘");
  await pause(300);
  expect(screen.queryByDisplayValue("카페 사이트")).toBeNull();
  expect(keptAsk()).toBeNull();
});

it("다른 창이 이전 버전을 복원했으면 저장된 초안을 불러온 뒤에도 질문과 답을 되살린다", async () => {
  withDraft();
  sessionStorage.setItem(TAB.ask, JSON.stringify(asked));
  draftStatus = 200;
  reply = (path) =>
    path.endsWith("/generations/old") ? Promise.resolve(oldJob({ restoredBase: "r0" })) : undefined;
  render(<Page />);
  fireEvent.click(await screen.findByRole("button", { name: "저장된 초안 불러오기" }));
  const box = (await screen.findByLabelText("대상 답")) as HTMLTextAreaElement;
  expect(box.value).toBe("퇴근한");
  expect(keptAsk()).toEqual(asked);
  expect(JSON.parse(sessionStorage.getItem(TAB.draft)!).baseRelease).toBe("r0");
});

for (const slow of [false, true])
  it(`고르는 창을 둔 채 새로 만들면 저장 충돌을 기다리지 않고 만든다 (${slow ? "느린" : "빠른"} 저장)`, async () => {
    withDraft({ ...ok, spec: other });
    const saving = answerLater();
    reply = (path, method) =>
      path.endsWith("/generations/old")
        ? Promise.resolve(oldJob({ revision: 2 }))
        : path.endsWith("/questions")
          ? Promise.resolve(Response.json({ questions: [QUESTION] }))
          : path.endsWith("/draft") && method === "POST"
            ? saving.wait.then((r) => r.clone())
            : undefined;
    const conflict = () =>
      saving.answer(Response.json({ detail: "draft changed elsewhere" }, { status: 409 }));
    if (!slow) conflict();
    render(<Page />);
    await screen.findByText(/어떤 내용으로 이어서 고칠지/);
    await sendNew("카페 사이트", true);
    await screen.findByText("누가 오나요?");
    if (slow) await waitFor(() => expect(saves()).toHaveLength(1), { timeout: 3000 });
    fireEvent.click(screen.getByRole("button", { name: "바로 만들기" }));
    await pause(100);
    if (slow) conflict();
    await pause(200);
    expect(generations()).toHaveLength(1);
  });

for (const key of ["key-1", undefined])
  it(`‘말고’가 든 글은 ${key ? "접수됐는지 모르면 그대로 같은 키로" : "남은 키가 없으면 지금처럼 잘라"} 보낸다`, async () => {
    const text = "꽃집 말고 카페 사이트로 바꿔줘";
    withDraft();
    sessionStorage.setItem(TAB.ask, JSON.stringify({ text, asked: true, key }));
    render(<Page />);
    const box = await input();
    await waitFor(() => expect(box.value).toBe(text));
    fireEvent.keyDown(box, { key: "Enter" });
    confirmNew();
    await waitFor(() => expect(generations()).toHaveLength(1));
    if (key) {
      expect(creations()).toHaveLength(1);
      expect(generations()[0]).toMatchObject({ key, body: { prompt: text, asked: true } });
    } else expect(generations()[0].body).toMatchObject({ prompt: "카페 사이트로 바꿔줘" });
  });

// 서버의 접수와 저장. 같은 키는 본문이 같아야 같은 작업을 주고, 새 요청은 version이 다르면 거절한다.
function server(draft: { version: number; spec: object }) {
  const jobs = new Map<string, { digest: string; jobId: string }>();
  const same = (a: object, b: object) => JSON.stringify(a) === JSON.stringify(b);
  const changed = () => Response.json({ detail: "draft changed elsewhere" }, { status: 409 });
  const last = () => sent[sent.length - 1];
  return {
    jobs,
    draft,
    accept(body: { version?: number }, key: string) {
      const digest = JSON.stringify(body, Object.keys(body).sort());
      const old = jobs.get(key);
      if (old)
        return old.digest === digest
          ? Response.json({ jobId: old.jobId, status: "running" }, { status: 202 })
          : Response.json({ detail: "key reused" }, { status: 409 });
      if (body.version !== undefined && body.version !== draft.version) return changed();
      const jobId = "job-" + (jobs.size + 1);
      jobs.set(key, { digest, jobId });
      return Response.json({ jobId, status: "running" }, { status: 202 });
    },
    reply(path: string, method: string) {
      if (path.endsWith("/generations") && method === "POST")
        return Promise.resolve(this.accept(last().body as object, last().key!));
      if (path.endsWith("/draft")) {
        if (method !== "POST") return Promise.resolve(Response.json({ ...ok, ...draft }));
        const body = last().body as { version: number; spec: object };
        if (body.version !== draft.version) return Promise.resolve(changed());
        if (!same(body.spec, draft.spec)) Object.assign(draft, { spec: body.spec, version: draft.version + 1 });
        return Promise.resolve(Response.json({ ...ok, ...draft }));
      }
      if (path.endsWith("/generations/old")) return Promise.resolve(oldJob());
      if (/\/generations\/job-/.test(path))
        return Promise.resolve(Response.json({ jobId: path.split("/").pop(), revision: 1, status: "running" }));
    },
  };
}
const resend = async () => {
  const box = await input();
  await waitFor(() => expect(box.value).toBe("카페 사이트"));
  fireEvent.keyDown(box, { key: "Enter" });
  confirmNew();
};
const conflict = () => screen.queryByText("다른 창에서 고친 내용이 있어요");

for (const version of [4, undefined]) {
  const name = version === undefined ? "version 없이 남은 옛 키" : "처음 보낸 version";
  const ask = { text: "카페 사이트", asked: true, key: "key-1", version };
  it(`접수된 뒤 새로고침하고 그대로 보내면 같은 작업을 받는다 (${name})`, async () => {
    withDraft();
    sessionStorage.setItem(TAB.ask, JSON.stringify(ask));
    const host = server({ version: 4, spec: ok.spec });
    host.accept({ prompt: ask.text, asked: true, ...(version !== undefined && { version }) } as object, "key-1");
    // 접수된 뒤 이 탭의 저장으로 번호가 올랐다.
    host.draft.version = 5;
    sessionStorage.setItem(TAB.version, "5");
    reply = (path, method) => host.reply(path, method);
    render(<Page />);
    await resend();
    await waitFor(() => expect(sessionStorage.getItem(TAB.job)).toBe("job-1"));
    expect(host.jobs.size).toBe(1);
    expect(generations()).toHaveLength(1);
    expect(generations()[0].key).toBe("key-1");
    expect((generations()[0].body as { version?: number }).version).toBe(version);
    expect(keptAsk()).toBeNull();
  });
  it(`접수되지 않은 요청을 새로고침 뒤 그대로 보내도 다른 창의 저장을 덮지 않고 묻는다 (${name})`, async () => {
    withDraft();
    sessionStorage.setItem(TAB.version, "4");
    sessionStorage.setItem(TAB.ask, JSON.stringify(ask));
    const host = server({ version: 5, spec: other });
    reply = (path, method) => host.reply(path, method);
    render(<Page />);
    await resend();
    await waitFor(() => expect(conflict()).not.toBeNull());
    await waitFor(async () => expect((await input()).value).toBe("카페 사이트"));
    await pause(1200);
    expect(host.jobs.size).toBe(0);
    expect(host.draft).toEqual({ version: 5, spec: other });
  });
  it(`접수되지 않은 요청은 이 탭이 저장한 뒤에도 막히지 않고 하나만 만든다 (${name})`, async () => {
    withDraft({ ...ok, spec: other });
    sessionStorage.setItem(TAB.version, "4");
    sessionStorage.setItem(TAB.ask, JSON.stringify(ask));
    const host = server({ version: 4, spec: ok.spec });
    reply = (path, method) => host.reply(path, method);
    render(<Page />);
    await input();
    await waitFor(() => expect(host.draft.version).toBe(5), { timeout: 3000 });
    await resend();
    await waitFor(() => expect(sessionStorage.getItem(TAB.job)).toBe("job-1"));
    expect(host.jobs.size).toBe(1);
    expect(conflict()).toBeNull();
  });
}

it("고르지 않고 새로 만든 요청은 본 version으로 보내고, 새로고침한 뒤 또 고르지 않고 보내도 같은 요청이다", async () => {
  withDraft();
  const live = { jobId: "live", revision: 1, spec: other };
  let cut = true;
  reply = (path, method) =>
    path.endsWith("/generations/old")
      ? Promise.resolve(oldJob({ conflict: { releaseId: "r2", jobId: "live" } }))
      : path.endsWith("/generations/live")
        ? Promise.resolve(Response.json({ ...live, status: "succeeded" }))
        : path.endsWith("/draft")
          ? Promise.resolve(
              method === "POST"
                ? Response.json({ detail: "invalid job or revision" }, { status: 409 })
                : Response.json({ ...live, version: 41 }),
            )
          : path.endsWith("/generations") && cut
            ? (leave(), Promise.reject(new TypeError("NetworkError")))
            : undefined;
  const { unmount } = render(<Page />);
  await screen.findByText(/어떤 내용으로 이어서 고칠지/);
  await sendNew("카페 사이트", true);
  await waitFor(() => expect(generations()).toHaveLength(1));
  expect(generations()[0].body).toEqual({ prompt: "카페 사이트", asked: true, version: 41 });
  await pause(100);
  expect(keptAsk()).toMatchObject({ key: generations()[0].key, version: 41 });
  unmount();
  cut = false;
  render(<Page />);
  await screen.findByText(/어떤 내용으로 이어서 고칠지/);
  await sendNew("카페 사이트", true);
  await waitFor(() => expect(generations()).toHaveLength(2));
  expect(generations()[1]).toEqual(generations()[0]);
});

it("떠나는 중 · 초안 번호가 달라 거절된 뒤의 확인이 끊겨도 다시 보내지 않고 요청을 남긴다", async () => {
  const checking = answerLater();
  reply = (path, method) =>
    path.endsWith("/generations")
      ? Promise.resolve(Response.json({ detail: "draft changed elsewhere" }, { status: 409 }))
      : path.endsWith("/draft") && method === "GET" && generations().length
        ? checking.wait
        : undefined;
  render(<Page />);
  const box = await input();
  fireEvent.change(box, { target: { value: "카페 사이트" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(generations()).toHaveLength(1));
  await pause(50);
  leave();
  checking.cut();
  await pause(200);
  expect(generations()).toHaveLength(1);
  expect(keptAsk()).toMatchObject({ text: "카페 사이트", asked: true });
});

it("고르지 않고 새로 만들며 답하는 동안 이전 초안의 저장이 충돌해도, 보낼 때 본 version으로 한 번 만든다", async () => {
  withDraft({ ...ok, spec: other });
  reply = (path, method) =>
    path.endsWith("/generations/old")
      ? Promise.resolve(oldJob({ revision: 2 }))
      : path.endsWith("/questions")
        ? Promise.resolve(Response.json({ questions: [QUESTION] }))
        : path.endsWith("/draft")
          ? Promise.resolve(
              method === "POST"
                ? Response.json({ detail: "draft changed elsewhere" }, { status: 409 })
                : Response.json({ ...ok, revision: 2, version: 41 }),
            )
          : undefined;
  render(<Page />);
  await screen.findByText(/어떤 내용으로 이어서 고칠지/);
  await sendNew("카페 사이트", true);
  await screen.findByText("누가 오나요?");
  await waitFor(() => expect(conflict()).not.toBeNull(), { timeout: 3000 });
  fireEvent.click(screen.getByRole("button", { name: "바로 만들기" }));
  await waitFor(() => expect(generations()).toHaveLength(1));
  expect(generations()[0].body).toMatchObject({ version: 41 });
  expect(saves()).toHaveLength(1);
});
