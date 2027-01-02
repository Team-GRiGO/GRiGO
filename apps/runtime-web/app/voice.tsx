import { FormEvent, ReactNode, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { actionColors } from "@grigo/renderer";

type Kind = "review" | "survey";
type Field = {
  id: string;
  type: "rating" | "choice" | "text" | "long" | "tags";
  label: string;
  required: boolean;
  options?: string[] | null;
  placeholder?: string;
};
type Config = {
  review: { enabled: boolean; prompt: string; tags: string[]; requireComment: boolean };
  survey: { enabled: boolean; title: string; questions: Field[] };
  consentPurpose: string;
};
type Offer = { voiceVersion: string; config: Config };
type Answer = string | number | string[];
const KINDS = ["review", "survey"] as const;

// packages/voice.py의 MAX_TEXT, MAX_COMMENT와 같다.
const LENGTHS = { text: 100, long: 1000 };
const FAILED = "보내지 못했어요. 쓴 내용은 그대로예요. 다시 눌러도 한 번만 저장돼요.";
const LIMIT = "지금은 의견이 많아 받을 수 없어요. 쓴 내용은 그대로 있으니 잠시 뒤 다시 보내 주세요.";
const patience = () => AbortSignal.timeout(15_000);

// 섹션 페이지의 iframe에는 바깥 CSS가 닿지 않아 띠의 모양은 띠와 함께 그린다.
const BAND = `
.voice { box-sizing: border-box; padding: 56px 6%; border-top: 1px solid #e7e9ee; font-family: "Pretendard Variable", Pretendard, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif; line-height: 1.6; word-break: keep-all; color: #17181c; background: #fff; }
.voice-band { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 20px; }
.voice h2 { margin: 0; font-size: 24px; line-height: 1.3; letter-spacing: -0.03em; }
.voice p { margin: 6px 0 0; font-size: 16px; color: #555a64; }
.voice-go { display: flex; flex-wrap: wrap; gap: 10px; }
.voice-go button { min-height: 48px; margin: 0; padding: 0 22px; border: 1px solid #8b909b; border-radius: 12px; line-height: 1.4; font-family: inherit; font-size: 16px; font-weight: 700; color: inherit; background: #fff; cursor: pointer; }
.voice-go button:first-child { border-color: color-mix(in srgb, var(--apply) 35%, #17181c); color: var(--apply-ink); background: var(--apply); }
.voice-go button:focus-visible { outline: 2px solid #17181c; outline-offset: 2px; }
@media (max-width: 600px) { .voice { padding-left: 20px; padding-right: 20px; } .voice-go { width: 100%; } .voice-go button { flex: 1 1 100%; } }`;

const fieldsOf = (kind: Kind, { review, survey }: Config): Field[] =>
  kind === "survey"
    ? survey.questions
    : [
        { id: "rating", type: "rating", label: review.prompt || "이용은 어떠셨나요?", required: true },
        ...(review.tags.length
          ? [{ id: "tags", type: "tags" as const, label: "해당하는 점", required: false, options: review.tags }]
          : []),
        {
          id: "comment",
          type: "long",
          label: "후기",
          required: review.requireComment,
          placeholder: "좋았던 점이나 아쉬웠던 점을 적어 주세요",
        },
      ];

// 질문이 바뀌어 없어지거나 종류가 달라진 답은 답하지 않은 것으로 본다.
function valueOf(f: Field, saved: Answer | undefined): Answer | undefined {
  if (f.type === "rating") return typeof saved === "number" ? saved : undefined;
  if (f.type === "tags") return Array.isArray(saved) ? saved.filter((t) => f.options!.includes(t)) : [];
  if (typeof saved !== "string") return undefined;
  if (f.type === "choice") return f.options!.includes(saved) ? saved : undefined;
  // 긴 글에서 짧은 글로 바뀌면 입력칸에 보이지 않는 줄바꿈이 남는다.
  return f.type === "text" ? saved.replace(/\s*\n\s*/g, " ") : saved;
}

// 페이지 끝의 리뷰·설문 버튼과 창. 받지 않거나 확인하지 못하면 아무것도 보여주지 않는다.
export function Voice({
  api,
  site,
  name,
  color = "#17181c",
  login,
  frame,
  spec,
}: {
  api: string;
  site: string;
  name?: string;
  color?: string;
  // 방문자 로그인을 받는 사이트인지. 로그인한 방문자의 의견에는 회원 번호가 함께 저장된다.
  login: boolean;
  // 섹션 페이지면 iframe 안의 문서. 다 그려지기 전이나 그리지 못했으면 비어 있다.
  frame?: Document | null | false;
  // 바뀌면 iframe 안을 새로 그린다.
  spec: object;
}) {
  const id = useId();
  // open은 지금 받는 종류다. 쓰던 글이 사라지지 않게 더는 받지 않는 종류의 창도 남긴다.
  const [{ open, offers }, set] = useState<{ open: Kind[]; offers: Partial<Record<Kind, Offer>> }>({
    open: [],
    offers: {},
  });
  const review = useRef<HTMLDialogElement>(null),
    survey = useRef<HTMLDialogElement>(null),
    opener = useRef<HTMLElement>(null);
  const at = `${api}/sites/${encodeURIComponent(site)}/voice`;

  // 받지 않으면 undefined, 확인하지 못했으면 오류
  async function load(): Promise<Offer | undefined> {
    const res = await fetch(at, { cache: "no-store", signal: patience() });
    if (res.status === 404 || res.status === 501) return;
    if (!res.ok) throw Error();
    const found = await res.json();
    return found.open && found.config ? found : undefined;
  }
  const take = (found: Offer) =>
    set(({ offers }) => {
      const open = KINDS.filter((kind) => found.config[kind].enabled);
      return { open, offers: { ...offers, ...Object.fromEntries(open.map((kind) => [kind, found])) } };
    });
  useEffect(() => {
    let active = true;
    load().then((found) => active && found && take(found), () => {});
    return () => {
      active = false;
    };
  }, [at]);

  if (!open.length || frame === null || frame === undefined) return null;
  const pops = { review, survey };
  const band = (
    <section className="voice" aria-labelledby={id} style={actionColors(color)}>
      <style>{BAND}</style>
      <div className="voice-band">
        <div>
          <h2 id={id}>이용해 보셨나요?</h2>
          <p>짧은 의견도 큰 도움이 돼요.</p>
        </div>
        <div className="voice-go">
          {open.map((kind) => (
            <button
              key={kind}
              type="button"
              aria-haspopup="dialog"
              onClick={(e) => {
                opener.current = e.currentTarget;
                pops[kind].current?.showModal();
              }}
            >
              {kind === "review" ? "리뷰 쓰기" : "설문 참여하기"}
            </button>
          ))}
        </div>
      </div>
    </section>
  );
  return (
    <>
      {frame ? <Inside page={frame} spec={spec}>{band}</Inside> : band}
      {KINDS.map((kind) => offers[kind] && (
        <Ask
          key={kind}
          pop={pops[kind]}
          kind={kind}
          offer={offers[kind]}
          name={name}
          color={color}
          login={login}
          send={(body, key) =>
            fetch(at + "/entries", {
              method: "POST",
              credentials: "include",
              headers: { "Content-Type": "application/json", "Idempotency-Key": key },
              body,
              signal: patience(),
            })
          }
          renew={async () => {
            const found = await load();
            // 이 종류를 더는 받지 않으면 쓰던 창이 사라지지 않게 보던 질문을 그대로 둔다.
            if (!found?.config[kind].enabled) return false;
            take(found);
            return true;
          }}
          // 섹션 페이지의 버튼은 iframe 안에 있어 브라우저가 포커스를 돌려주지 못한다.
          onClose={() => opener.current?.focus()}
        />
      ))}
    </>
  );
}

// 섹션 페이지는 iframe 안에서 스크롤하므로 그 문서의 끝에 붙인다.
function Inside({ page, spec, children }: { page: Document; spec: object; children: ReactNode }) {
  const [end, place] = useState<HTMLElement>();
  useEffect(() => {
    const at = page.createElement("div");
    page.body.append(at);
    place(at);
    return () => at.remove();
  }, [page, spec]);
  return end && createPortal(children, end);
}

function Ask({
  pop,
  kind,
  offer: { voiceVersion, config },
  name,
  color,
  login,
  send: post,
  renew,
  onClose,
}: {
  pop: React.RefObject<HTMLDialogElement | null>;
  kind: Kind;
  offer: Offer;
  name?: string;
  color: string;
  login: boolean;
  send: (body: string, key: string) => Promise<Response>;
  // 새 질문을 받으면 true, 더는 받지 않으면 false
  renew: () => Promise<boolean>;
  onClose: () => void;
}) {
  const id = useId();
  const [answers, setAnswers] = useState<Record<string, Answer>>({}),
    [consent, agree] = useState(false),
    [wrong, setWrong] = useState<Record<string, string>>({}),
    [message, say] = useState(""),
    [state, set] = useState<"open" | "sending" | "done" | "closed">("open");
  // 내용마다 번호를 기억한다. 고쳤다가 되돌려 다시 보내도 한 건만 저장한다.
  const keys = useRef(new Map<string, string>());
  const fields = fieldsOf(kind, config);
  const word = kind === "review" ? "리뷰" : "설문";

  // 목적과 질문이 달라질 수 있으므로 동의를 다시 받는다. 다른 창에서 새 질문을 받았을 때도 같다.
  useEffect(() => agree(false), [voiceVersion]);
  // 입력칸의 잠금이 풀린 화면이 그려진 뒤에 옮겨야 포커스가 간다. 창이 닫혀 있으면 옮겨지지 않는다.
  useEffect(() => {
    if (state === "sending") return;
    const bad = pop.current?.querySelector<HTMLElement>('[aria-invalid="true"]');
    const first = bad?.matches("fieldset") ? bad.querySelector<HTMLElement>("input:checked, input") : bad;
    (first ?? pop.current?.querySelector<HTMLElement>(".apply-send"))?.focus();
  }, [state, pop]);

  async function send(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (state === "sending") return;
    const values = Object.fromEntries(
      fields.map((f) => [f.id, valueOf(f, answers[f.id])]).filter(([, value]) => value !== undefined),
    );
    const body = JSON.stringify({
      kind,
      voiceVersion,
      ...(kind === "review" ? values : { answers: values }),
      consent,
    });
    const key = keys.current.get(body) ?? crypto.randomUUID();
    keys.current.set(body, key);
    set("sending");
    say("");
    setWrong({});
    try {
      const res = await post(body, key);
      if (res.ok) {
        keys.current.clear();
        setAnswers({});
        agree(false);
        return set("done");
      }
      if (res.status === 403 || res.status === 404) return set("closed");
      const detail = res.status === 409 || res.status === 422 ? (await res.json()).detail : undefined;
      if (detail === "VOICE_CHANGED") {
        if (!(await renew())) return set("closed");
        agree(false);
        say("질문이 바뀌었어요. 쓴 내용은 남겨 뒀어요. 확인하고 다시 동의해 주세요.");
      } else if (res.status === 409) {
        // 이 번호는 다른 내용에 쓰였다. 다음에는 새 번호로 보낸다.
        keys.current.delete(body);
        say("보내지 못했어요. 쓴 내용은 그대로예요. 다시 보내 주세요.");
      } else if (detail?.fields) {
        setWrong(detail.fields);
        say("표시한 항목을 확인해 주세요.");
      } else say(res.status === 429 ? LIMIT : FAILED);
    } catch {
      say(FAILED);
    }
    set("open");
  }

  const why = (key: string) =>
    wrong[key] && (
      <p className="apply-wrong" id={id + "-" + key + "-wrong"}>
        {wrong[key]}
      </p>
    );
  const marks = (key: string) => ({
    "aria-invalid": !!wrong[key],
    "aria-describedby": wrong[key] ? id + "-" + key + "-wrong" : undefined,
  });
  function field(f: Field) {
    const value = valueOf(f, answers[f.id]);
    // 꼭 답하지 않아도 되는 항목은 고른 것을 다시 누르면 취소된다.
    const undo = (same: boolean) => () => {
      if (same && !f.required) setAnswers(({ [f.id]: _, ...rest }) => rest);
    };
    const save = (next: Answer) => setAnswers((now) => ({ ...now, [f.id]: next }));
    const label = (
      <>
        {f.label}
        {!f.required && <small> (선택)</small>}
      </>
    );
    if (f.type === "text" || f.type === "long") {
      const common = {
        ...marks(f.id),
        id: id + "-" + f.id,
        "aria-required": f.required,
        value: (value as string) ?? "",
        placeholder: f.placeholder,
        maxLength: LENGTHS[f.type],
        onChange: (e: { target: { value: string } }) => save(e.target.value),
      };
      return (
        <div className="apply-field" key={f.id}>
          <label htmlFor={id + "-" + f.id}>{label}</label>
          {f.type === "text" ? <input {...common} /> : <textarea {...common} rows={kind === "review" ? 4 : 3} />}
          {kind === "review" && (
            <span className="voice-count">{common.value.length.toLocaleString()} / 1,000</span>
          )}
          {why(f.id)}
        </div>
      );
    }
    const picked = (value as string[]) ?? [];
    return (
      <div className="apply-field" key={f.id}>
        <fieldset
          {...marks(f.id)}
          className={f.type === "rating" ? "voice-stars" : "voice-tags"}
          role={f.type === "tags" ? undefined : "radiogroup"}
          aria-required={f.type === "tags" ? undefined : f.required}
        >
          <legend>{label}</legend>
          <div>
            {f.type === "rating" ? (
              <>
                {[1, 2, 3, 4, 5].map((n) => (
                  <label key={n} className={n <= ((value as number) ?? 0) ? "on" : undefined}>
                    <input
                      type="radio"
                      name={id + f.id}
                      aria-label={n + "점"}
                      checked={value === n}
                      onChange={() => save(n)}
                      onClick={undo(value === n)}
                    />
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3l-5.6 2.9 1.1-6.2L3 9.6l6.2-.9z" />
                    </svg>
                  </label>
                ))}
                <span aria-hidden="true">{value ? value + "점" : "별을 눌러 주세요"}</span>
              </>
            ) : (
              f.options!.map((o) => (
                <label key={o}>
                  <input
                    type={f.type === "tags" ? "checkbox" : "radio"}
                    name={id + f.id}
                    checked={f.type === "tags" ? picked.includes(o) : value === o}
                    onClick={f.type === "tags" ? undefined : undo(value === o)}
                    onChange={() =>
                      save(f.type !== "tags" ? o : picked.includes(o) ? picked.filter((t) => t !== o) : [...picked, o])
                    }
                  />
                  {o}
                </label>
              ))
            )}
          </div>
        </fieldset>
        {why(f.id)}
      </div>
    );
  }

  return (
    <dialog
      ref={pop}
      className="apply voice-ask"
      aria-labelledby={id}
      style={actionColors(color)}
      onClose={() => {
        // 마감 안내를 닫고 다시 열면 쓴 내용을 볼 수 있다.
        if (state !== "sending") set("open");
        onClose();
      }}
    >
      <header>
        <h2 id={id}>{kind === "review" ? "리뷰 쓰기" : config.survey.title || "설문 참여하기"}</h2>
        <button type="button" aria-label="닫기" onClick={() => pop.current?.close()}>
          ✕
        </button>
      </header>
      {state === "done" || state === "closed" ? (
        <div className="apply-done" role="status">
          {state === "done" ? (
            <>
              <b>{kind === "review" ? "리뷰를" : "설문을"} 보냈어요</b>
              <p>소중한 의견 고마워요. {name ? name + "에서" : "사이트 운영자가"} 확인할게요.</p>
            </>
          ) : (
            <p>
              지금은 의견을 받지 않아요.
              <br />
              쓴 내용은 창을 다시 열면 볼 수 있어요.
            </p>
          )}
          <button type="button" className="apply-send" onClick={() => pop.current?.close()}>
            {state === "done" ? "확인" : "닫기"}
          </button>
        </div>
      ) : (
        // 브라우저의 기본 검사가 먼저 막으면 항목 옆의 안내가 나오지 않는다.
        <form noValidate onSubmit={send}>
          {/* 보내는 동안 고친 내용은 저장되지 않으므로 잠근다. */}
          <fieldset disabled={state === "sending"}>
            {fields.map(field)}
            <p className="voice-who">
              {!login && "이름 없이 "}
              {name ? name + "에" : "사이트 운영자에게"} 전달돼요. 페이지에는 공개되지 않아요. 연락처는 적지 말아
              주세요.
            </p>
            <div className="apply-consent">
              <input
                id={id + "consent"}
                type="checkbox"
                aria-required
                aria-invalid={!!wrong.consent}
                aria-describedby={id + "why" + (wrong.consent ? " " + id + "-consent-wrong" : "")}
                checked={consent}
                onChange={(e) => agree(e.target.checked)}
              />
              <div>
                <label htmlFor={id + "consent"}>개인정보 수집·이용에 동의해요</label>
                <small id={id + "why"}>
                  목적: {config.consentPurpose}
                  <br />
                  항목:{" "}
                  {[
                    ...(kind === "survey"
                      ? ["설문에 답한 내용"]
                      : ["별점", ...(config.review.tags.length ? ["해당하는 점"] : []), "후기"]),
                    ...(login ? ["로그인한 경우 회원 번호"] : []),
                  ].join(", ")}
                </small>
              </div>
            </div>
            {why("consent")}
            {message && (
              <p className="apply-wrong" role="alert">
                {message}
              </p>
            )}
            <button className="apply-send">
              {state === "sending"
                ? "보내는 중"
                : message === FAILED || message === LIMIT
                  ? "다시 보내기"
                  : word + " 보내기"}
            </button>
          </fieldset>
        </form>
      )}
    </dialog>
  );
}
