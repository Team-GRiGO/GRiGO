import {
  FormEvent,
  RefObject,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import type { FormConfig } from "./index";
import { actionColors } from "./appearance";

const LENGTHS = { text: 100, long: 2000, phone: 20, email: 254, choice: 40 };

// 신청 버튼을 누르면 페이지 위에 열리는 창. 닫아도 보내기 전의 내용은 남는다.
export function Apply({
  pop,
  send: post,
  form,
  version,
  color = "#17181c",
  note,
  renew,
  what = "신청",
  done = "접수했어요",
  start = {},
  refused,
}: {
  pop: RefObject<HTMLDialogElement | null>;
  // 신청을 보낸다. 공개 화면은 접수하고 Studio의 체험은 검사만 한다.
  send: (
    body: {
      formVersion: string;
      answers: Record<string, string>;
      consent: boolean;
    },
    key: string,
  ) => Promise<Response>;
  form: FormConfig;
  version: string;
  color?: string;
  // 제목 아래에 붙이는 안내
  note?: string;
  // 새 폼을 받으면 true
  renew: () => Promise<boolean>;
  // 안내에 쓰는 말과 다 보낸 뒤의 제목. 예약 창도 이 창을 쓴다.
  what?: string;
  done?: string;
  // 미리 채워 둘 답
  start?: Record<string, string>;
  // HTTP 성공이어도 실제로 접수되지 않았으면 그 이유를 알린다.
  refused?: (res: Response) => Promise<string | undefined>;
}) {
  const failed = `${what}을 보내지 못했어요. 입력한 내용은 그대로 있으니 다시 보내 주세요.`;
  const id = useId();
  const [answers, setAnswers] = useState<Record<string, string>>(start),
    [consent, agree] = useState(false),
    [wrong, setWrong] = useState<Record<string, string>>({}),
    [message, say] = useState(""),
    [state, set] = useState<"open" | "sending" | "done">("open");
  // 폼이 바뀌어 없어진 보기는 고르지 않은 것으로 본다.
  const valueOf = (f: FormConfig["fields"][number]) => {
    const value = answers[f.id] ?? "";
    return f.type === "choice" && !f.options!.includes(value) ? "" : value;
  };
  // 같은 내용을 다시 보내면 같은 번호를 써서 한 건만 접수한다.
  const last = useRef({ key: "", body: "" });

  // 입력칸의 잠금이 풀린 화면이 그려진 뒤에 옮겨야 포커스가 간다.
  useEffect(() => {
    const [first] = Object.keys(wrong);
    if (first)
      pop.current?.querySelector<HTMLElement>(`[name="${first}"]`)?.focus();
  }, [wrong, pop]);

  async function send(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (state === "sending") return;
    const entry = {
      formVersion: version,
      // 폼이 바뀌어 없어진 항목은 보내지 않는다.
      answers: Object.fromEntries(form.fields.map((f) => [f.id, valueOf(f)])),
      consent,
    };
    const body = JSON.stringify(entry);
    if (last.current.body !== body)
      last.current = { key: crypto.randomUUID(), body };
    set("sending");
    say("");
    setWrong({});
    try {
      const res = await post(entry, last.current.key);
      const said = await refused?.(res.clone());
      if (said) {
        // 성공 응답에 취소된 이전 접수가 오면 다음 제출은 새 요청이다.
        if (res.ok) last.current = { key: "", body: "" };
        if (res.ok || res.status === 409) agree(false);
        set("open");
        return say(said);
      }
      if (res.ok) {
        last.current = { key: "", body: "" };
        setAnswers({});
        agree(false);
        return set("done");
      }
      if (res.status === 409) {
        // 목적과 항목이 달라질 수 있으므로 동의를 다시 받는다.
        agree(false);
        const renewed = await renew();
        set("open");
        return say(
          renewed
            ? "신청 항목이 바뀌었어요. 확인하고 다시 동의해 주세요."
            : "지금은 신청을 받지 않아요.",
        );
      }
      set("open");
      if (res.status === 403 || res.status === 404)
        return say(`지금은 ${what}을 받지 않아요.`);
      if (res.status === 429)
        return say(
          `${what}이 많아 지금은 받을 수 없어요. 잠시 뒤 다시 보내 주세요.`,
        );
      const fields = res.status === 422 && (await res.json()).detail?.fields;
      if (!fields) return say(failed);
      setWrong(fields);
      say("표시한 항목을 확인해 주세요.");
    } catch {
      set("open");
      say(failed);
    }
  }

  return (
    <dialog
      ref={pop}
      className="apply"
      aria-labelledby={id}
      style={actionColors(color)}
      onClose={() => {
        if (state === "done") set("open");
        // 다시 고르고 열었을 때 앞의 거절 이유가 남지 않게 한다.
        if (refused) say("");
      }}
    >
      <header>
        <h2 id={id}>{form.title}</h2>
        <button
          type="button"
          aria-label="닫기"
          onClick={() => pop.current?.close()}
        >
          ✕
        </button>
      </header>
      {note && <p className="apply-note">{note}</p>}
      {state === "done" ? (
        <div className="apply-done" role="status">
          <b>{done}</b>
          <p>{form.doneMessage}</p>
          <button
            type="button"
            className="apply-send"
            onClick={() => pop.current?.close()}
          >
            확인
          </button>
        </div>
      ) : (
        <form onSubmit={send}>
          {/* 보내는 동안 고친 내용은 접수되지 않으므로 잠근다. */}
          <fieldset disabled={state === "sending"}>
            {form.fields.map((f) => {
              const at = id + f.id;
              const common = {
                id: at,
                name: f.id,
                required: f.required,
                value: valueOf(f),
                "aria-invalid": !!wrong[f.id],
                "aria-describedby": wrong[f.id] ? at + "-wrong" : undefined,
                onChange: (e: { target: { value: string } }) => {
                  const { value } = e.target;
                  setAnswers((now) => ({ ...now, [f.id]: value }));
                },
              };
              return (
                <div className="apply-field" key={f.id}>
                  <label htmlFor={at}>
                    {f.label}
                    {!f.required && <small> (선택)</small>}
                  </label>
                  {f.type === "choice" ? (
                    <select {...common}>
                      <option value="">골라 주세요</option>
                      {f.options!.map((o) => (
                        <option key={o}>{o}</option>
                      ))}
                    </select>
                  ) : f.type === "long" ? (
                    <textarea {...common} rows={4} maxLength={LENGTHS.long} />
                  ) : (
                    <input
                      {...common}
                      type={f.type === "phone" ? "tel" : f.type}
                      autoComplete={
                        f.type === "phone"
                          ? "tel"
                          : f.type === "email"
                            ? "email"
                            : undefined
                      }
                      maxLength={LENGTHS[f.type]}
                    />
                  )}
                  {wrong[f.id] && (
                    <p className="apply-wrong" id={at + "-wrong"}>
                      {wrong[f.id]}
                    </p>
                  )}
                </div>
              );
            })}
            {/* 보관 기간은 아직 정하지 않았다. 정한 뒤 여기에 적고 운영에서 접수를 켠다. */}
            <div className="apply-consent">
              <input
                id={id + "consent"}
                aria-describedby={id + "why"}
                type="checkbox"
                name="consent"
                required
                checked={consent}
                onChange={(e) => agree(e.target.checked)}
              />
              <div>
                <label htmlFor={id + "consent"}>
                  개인정보 수집·이용에 동의해요
                </label>
                <small id={id + "why"}>
                  목적: {form.purpose}
                  <br />
                  항목: {form.fields.map((f) => f.label).join(", ")}
                </small>
              </div>
            </div>
            {message && (
              <p className="apply-wrong" role="alert">
                {message}
              </p>
            )}
            <button className="apply-send">
              {state === "sending" ? "보내는 중" : form.submitLabel}
            </button>
          </fieldset>
        </form>
      )}
    </dialog>
  );
}
