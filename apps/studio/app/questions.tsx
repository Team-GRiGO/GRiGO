"use client";
import { Fragment, RefObject, useRef, useState } from "react";
import { offline } from "@grigo/renderer";
import { DOWN, Icon } from "./icons";

// 만든 뒤 AI가 알리는 확인할 점과 더 채우기 위한 질문. 확인할 점(notes)은 API에 아직 없고 이름은 FE 제안이다.
export type Note = {
  id: string;
  title: string;
  detail: string;
  // 공개하기 전에 꼭 바꿔야 하는 것은 접지 않는다.
  required: boolean;
};
export type Question = {
  id: string;
  label: string;
  text: string;
  example?: string;
  // 고를 수 있는 예상 대답. 만들기 전에 묻는 질문에만 있다.
  options?: string[];
  type: "text" | "photo";
};

// 문장이 끝날 때마다 줄을 바꾼다.
export const lines = (text: string) => text.replace(/([.?!]) /g, "$1\n");
// 생성과 수정 요청이 받는 글 길이
export const LIMIT = 2000;
export const ANSWERS = "아래 답한 내용을 페이지에 넣어줘.";
export const LATER =
  "답하지 않아도 괜찮아요. 바꾸고 싶은 점을 바로 말해도 돼요.";
// 실제 후기 없이 후기를 넣어 달라고 하면 AI가 거절한다(#84). 후기 칩은 바로 보내지 않고 이 질문을 연다.
// 문구와 예시는 workers/ai/questions.py의 reviews 질문과 같다.
export const REVIEWS: Question = {
  id: "reviews",
  label: "후기",
  text: "실제로 받은 후기가 있나요? 받은 그대로 붙여 주세요.",
  example: "이지은: 처음인데도 쉽게 따라 했어요",
  type: "text",
};

// 처음 요청 뒤에 답을 붙여 페이지를 만드는 요청 하나로 합친다. 건너뛴 질문은 넣지 않는다.
export const withAnswers = (
  first: string,
  list: Question[],
  answers: string[],
) => {
  const told = list.flatMap((q, i) =>
    answers[i] ? ["- " + q.label + ": " + answers[i]] : [],
  );
  return told.length ? [first, "", ...told].join("\n") : first;
};

type State = {
  list: Question[];
  at: number;
  answers: string[];
  // later는 질문을 닫아 둔 것, review는 답을 모아 확인하는 것이다.
  mode: "ask" | "review" | "later";
  // 확인하다가 답 하나를 고치는 중
  editing: boolean;
  // 만들기 전에 묻는 것이면 처음 요청
  before?: { first: string };
};

// 질문을 하나씩 묻고 답을 모은다. 답은 채팅 입력창(draft)에 쓴다.
export function useQuestions({
  draft,
  setDraft,
  input,
  onFocus,
  onLater,
  onTooLong,
  onDone,
}: {
  draft: string;
  setDraft: (value: string) => void;
  input: RefObject<HTMLTextAreaElement | null>;
  onFocus: () => void;
  // 처음 닫을 때 한 번만 부른다.
  onLater: () => void;
  onTooLong: () => void;
  // 만들기 전 질문을 마쳤을 때
  onDone: (first: string, list: Question[], answers: string[]) => void;
}) {
  const [state, set] = useState<State>();
  const told = useRef(false);
  const now = state?.mode === "ask" ? state.list[state.at] : undefined;
  const saved = state?.answers[state.at] ?? "";
  const count = state?.answers.filter(Boolean).length ?? 0;
  const request = state
    ? [
        ANSWERS,
        ...state.list.flatMap((q, i) =>
          state.answers[i] ? ["- " + q.label + ": " + state.answers[i]] : [],
        ),
      ].join("\n")
    : "";

  function open(list: Question[] = []) {
    // 사진을 보내는 API가 없어 실제 모드에서는 사진을 묻지 않는다.
    const asks = list.filter((q) => offline || q.type !== "photo");
    told.current = false;
    set(
      asks.length
        ? {
            list: asks,
            at: 0,
            answers: asks.map(() => ""),
            // 기다리며 써 둔 요청이 답으로 보내지지 않게 질문을 닫아 둔다.
            mode: input.current?.value.trim() ? "later" : "ask",
            editing: false,
          }
        : undefined,
    );
  }
  // 만들기 전에 묻는다. 모두 답하거나 건너뛰면 onDone을 부른다. from은 새로고침하기 전까지의 답이다.
  function ask(
    first: string,
    list: Question[],
    from: { at?: number; answers?: string[] } = {},
  ) {
    set({
      list,
      at: from.at ?? 0,
      answers: from.answers ?? list.map(() => ""),
      mode: "ask",
      editing: false,
      before: { first },
    });
  }
  function finish(answers: string[]) {
    const { list, before } = state!;
    if (withAnswers(before!.first, list, answers).length > LIMIT)
      return onTooLong();
    set(undefined);
    setDraft("");
    onDone(before!.first, list, answers);
  }
  // 질문을 옮기면 입력창에는 그 질문에 써 둔 답을 보여준다.
  function move(at: number, answers: string[], editing = false) {
    if (!state) return;
    const end = at >= state.list.length;
    if (end && state.before) return finish(answers);
    const mode = !end ? "ask" : answers.some(Boolean) ? "review" : "later";
    if (mode === "later") tell();
    set({ ...state, at, answers, mode, editing });
    // 답이 아니라 따로 쓰던 글이 있으면 지우지 않는다.
    if (now?.type === "text" || !draft.trim())
      setDraft(!end && state.list[at].type === "text" ? answers[at] : "");
    onFocus();
  }
  function tell() {
    if (!told.current) onLater();
    told.current = true;
  }
  const put = (text: string) =>
    state!.answers.map((a, i) => (i === state!.at ? text : a));
  const after = () => (state!.editing ? state!.list.length : state!.at + 1);
  function over(text: string) {
    return (
      !!state?.before &&
      withAnswers(state.before.first, state.list, put(text)).length > LIMIT
    );
  }

  return {
    state,
    now,
    count,
    request,
    answered: !!saved,
    tooLong: request.length > LIMIT,
    // 답을 붙이면 한 번에 보낼 수 있는 길이를 넘는지
    over,
    open,
    ask,
    // 남은 질문을 모두 건너뛴다. 쓰던 답은 함께 보낸다.
    make: () => {
      const text = draft.trim();
      finish(text ? put(text) : state!.answers);
    },
    close: () => set(undefined),
    answer: (text: string) => move(after(), put(text)),
    // 이미 답한 질문은 답을 그대로 두고 넘어간다.
    skip: () => move(after(), state!.answers),
    back: () =>
      move(
        state!.at - 1,
        now?.type === "text" ? put(draft.trim()) : state!.answers,
      ),
    fix: (at: number) => move(at, state!.answers, true),
    review: () => state && move(state.list.length, state.answers),
    resume() {
      const next = state!.answers.findIndex((a) => !a);
      move(next < 0 ? state!.list.length : next, state!.answers);
    },
    later() {
      if (!state) return;
      tell();
      set({ ...state, mode: "later", editing: false });
      // 쓰던 글은 남긴다. 써 둔 답을 불러온 것이면 비운다.
      if (draft === saved) setDraft("");
      onFocus();
    },
  };
}
export type Questions = ReturnType<typeof useQuestions>;

export function Notes({ notes }: { notes: Note[] }) {
  const [open, setOpen] = useState(false);
  const must = notes.filter((n) => n.required),
    rest = notes.filter((n) => !n.required);
  if (!notes.length) return null;
  const items = (list: Note[]) =>
    list.map((n) => (
      <li key={n.id}>
        <b>{n.title}</b>
        <span className="g-lines">{lines(n.detail)}</span>
      </li>
    ));
  return (
    <div className="g-notes">
      {must.length > 0 && <ul>{items(must)}</ul>}
      {rest.length > 0 && (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open
            ? "접기"
            : "확인할 점 " +
              rest.length +
              "개" +
              (must.length ? " 더 보기" : " 보기")}
          <Icon size={16} weight={2} d={DOWN} />
        </button>
      )}
      {open && <ul>{items(rest)}</ul>}
    </div>
  );
}

// 대화 끝에 한 장만 둔다. 다음 질문은 같은 자리에서 바뀐다.
export function QuestionCard({
  questions,
  busy,
  onSubmit,
  onPick,
}: {
  questions: Questions;
  busy: boolean;
  onSubmit: () => void;
  // 예상 대답을 골랐을 때. 입력창에 써서 보낸 것과 같다.
  onPick: (text: string) => void;
}) {
  const { state, now, count } = questions;
  const picker = useRef<HTMLInputElement>(null);
  if (!state) return null;
  if (state.mode === "later")
    return (
      <div className="g-chips">
        <button className="g-chip" type="button" onClick={questions.resume}>
          질문에 이어서 답하기
        </button>
        {count > 0 && (
          <button className="g-chip" type="button" onClick={questions.review}>
            답한 {count}개 넣기
          </button>
        )}
      </div>
    );
  if (!now)
    return (
      <div className="g-ai">
        답한 내용을 페이지에 넣을까요?
        <div className="g-ask">
          <ul className="g-answers">
            {state.list.map(
              (q, i) =>
                state.answers[i] && (
                  <li key={q.id}>
                    <b>{q.label}</b>
                    <span title={state.answers[i]}>{state.answers[i]}</span>
                    <button
                      className="g-ask-link"
                      type="button"
                      aria-label={q.label + " 답 고치기"}
                      onClick={() => questions.fix(i)}
                    >
                      고치기
                    </button>
                  </li>
                ),
            )}
          </ul>
          {questions.tooLong && (
            <p className="g-ask-error" role="alert">
              답이 너무 길어요. 조금 줄여주세요.
            </p>
          )}
          <button
            className="g-btn g-btn--primary g-btn--md"
            type="button"
            disabled={busy || questions.tooLong}
            onClick={onSubmit}
          >
            페이지에 넣기
          </button>
        </div>
      </div>
    );
  const card = (
    <div className="g-ai">
      {state.before
        ? "만들기 전에 몇 가지만 알려 주세요."
        : "몇 가지만 알려 주시면 페이지를 더 채울 수 있어요."}
      <div className="g-ask" role="group" aria-label={now.label + " 질문"}>
        <small>
          {state.at + 1}/{state.list.length}
        </small>
        <b className="g-lines">{lines(now.text)}</b>
        {now.example && <p>예: {now.example}</p>}
        {now.options && (
          <div className="g-chips">
            {now.options.map((text) => (
              <button
                className="g-chip"
                type="button"
                key={text}
                disabled={busy}
                onClick={() => onPick(text)}
              >
                {text}
              </button>
            ))}
          </div>
        )}
        {now.type === "photo" && (
          <>
            <button
              className="g-btn g-btn--md"
              type="button"
              onClick={() => picker.current?.click()}
            >
              사진 고르기
            </button>
            <input
              ref={picker}
              type="file"
              accept="image/*"
              multiple
              hidden
              onChange={(e) => {
                const n = e.target.files?.length;
                e.target.value = "";
                if (n) questions.answer("사진 " + n + "장");
              }}
            />
          </>
        )}
        <div className="g-ask-foot">
          {state.at > 0 && !state.editing && (
            <button
              className="g-ask-link"
              type="button"
              onClick={questions.back}
            >
              이전
            </button>
          )}
          <button className="g-ask-link" type="button" onClick={questions.skip}>
            {state.editing
              ? "그대로 두기"
              : questions.answered
                ? "다음"
                : "건너뛰기"}
          </button>
          {!state.editing && (
            <button
              className="g-ask-link"
              type="button"
              onClick={state.before ? questions.make : questions.later}
            >
              {state.before ? "바로 만들기" : "나중에 할게요"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
  if (!state.before) return card;
  // 앞에서 주고받은 말을 대화처럼 남긴다. ‘이전’으로 돌아가면 그 답부터 다시 묻는다.
  return (
    <>
      {state.list.slice(0, state.at).map(
        (q, i) =>
          state.answers[i] && (
            <Fragment key={q.id}>
              <div className="g-ai">{q.text}</div>
              <div className="g-me">{state.answers[i]}</div>
            </Fragment>
          ),
      )}
      {card}
    </>
  );
}
