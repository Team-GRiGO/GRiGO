import { useEffect, useRef, useState } from "react";
import { Apply, isSections, type FormConfig, type Spec } from "@grigo/renderer";
import { detailOf, proposeForm, setTakesForms, statusOf, takesForms, tryForm } from "./api";
import { useTitle } from "./publish";

type Field = FormConfig["fields"][number];
const TYPES: [Field["type"], string][] = [
  ["text", "짧은 글"],
  ["long", "긴 글"],
  ["phone", "전화번호"],
  ["email", "이메일"],
  ["choice", "고르기"],
];
// 신청 창을 여는 버튼이 가리키는 곳. packages/sitespec의 APPLY와 같다.
const APPLY = "open-apply";
// 서버도 같은 말을 막는다(packages/sitespec의 SECRETS). 여기서는 저장하기 전에 알려주기만 한다.
const SECRETS =
  /주민(등록)?번호|외국인등록번호|여권번호|면허(증)?번호|비밀번호|패스워드|password|카드번호|cvc|cvv/i;
const BLANK: FormConfig = {
  title: "문의하기",
  purpose: "문의 확인과 답변",
  submitLabel: "보내기",
  doneMessage: "문의를 받았어요. 확인하고 연락드릴게요.",
  fields: [
    { id: "name", type: "text", label: "이름", required: true },
    { id: "phone", type: "phone", label: "연락처", required: true },
    { id: "memo", type: "long", label: "문의 내용", required: false },
  ],
};

// 서버가 저장하는 모양과 같게 앞뒤 빈칸과 빈 보기를 지운다. 다르면 저장한 내용을 바뀐 것으로 본다.
const tidy = (form: FormConfig): FormConfig => ({
  title: form.title.trim(),
  purpose: form.purpose.trim(),
  submitLabel: form.submitLabel.trim(),
  doneMessage: form.doneMessage.trim(),
  fields: form.fields.map(({ options, ...f }) => ({
    ...f,
    label: f.label.trim(),
    ...(f.type === "choice" && {
      options: (options ?? []).map((o) => o.trim()).filter(Boolean),
    }),
  })),
});

// 넣을 수 없는 이유. 없으면 빈 글자다.
function problemOf({ fields, ...words }: FormConfig) {
  if (Object.values(words).some((w) => !w)) return "비어 있는 칸을 채워 주세요.";
  if (fields.some((f) => !f.label)) return "항목 이름을 모두 적어 주세요.";
  if (fields.some((f) => SECRETS.test(f.label.replace(/\s/g, ""))))
    return "주민등록번호, 비밀번호, 카드번호 같은 정보는 물을 수 없어요.";
  for (const { label, options } of fields)
    if (
      options &&
      (options.length < 2 ||
        options.length > 10 ||
        new Set(options).size < options.length ||
        options.some((o) => o.length > 40))
    )
      return `‘${label}’의 보기는 서로 다르게 2~10개, 40자 안으로 적어 주세요.`;
  if (!fields.some((f) => f.required && ["phone", "email"].includes(f.type)))
    return "답을 보낼 수 있게 전화번호나 이메일 하나는 꼭 받아야 해요.";
  return "";
}

// 블록은 20개까지라 신청 버튼을 더 넣을 수 없는 페이지.
const full = (spec: Spec) =>
  !isSections(spec) && spec.blocks.length >= 20 && !opens(spec);
// 글에 같은 말이 있어도 버튼으로 보지 않게 버튼이 가리키는 칸만 본다.
export const opens = (spec: Spec) =>
  new RegExp(`"(action|target|targetId)":"${APPLY}"`).test(JSON.stringify(spec.blocks));

// 폼을 넣거나 뺀 페이지. 글 블록 페이지에는 폼을 여는 버튼도 함께 넣고 뺀다.
export function withForm(spec: Spec, form?: FormConfig): Spec {
  const { form: _, ...rest } = spec;
  if (isSections(spec)) return form ? { ...rest, form } : rest;
  if (!form)
    return { ...rest, blocks: spec.blocks.filter((b) => b.targetId !== APPLY) };
  if (opens(spec))
    return {
      ...rest,
      form,
      // 따로 고치지 않은 버튼 글은 폼의 버튼 글을 따라간다.
      blocks: spec.blocks.map((b) =>
        b.targetId === APPLY && b.text === spec.form?.submitLabel
          ? { ...b, text: form.submitLabel }
          : b,
      ),
    };
  const blocks = [...spec.blocks];
  const at = blocks.findIndex((b) => b.type === "button");
  // 서버는 처음 만든 페이지와 비교하므로 지운 블록의 id와도 겹치지 않아야 한다.
  const id = "apply-" + crypto.randomUUID().slice(0, 8);
  const button = { id, type: "button", text: form.submitLabel, targetId: APPLY };
  blocks.splice(at < 0 ? blocks.length : at + 1, 0, button);
  return { ...rest, blocks, form };
}

// 신청 폼을 만들고 확인하는 화면. AI가 쓴 폼도 여기서 넣기를 눌러야 페이지에 들어간다.
export function FormSetup({
  site,
  spec,
  form = spec.form,
  onForm,
  request,
  onAsked,
  locked,
  onSave,
  onBack,
  onExpired,
}: {
  site: string;
  spec: Spec;
  // 아직 페이지에 넣지 않은 폼. 화면을 옮겨도 남는다.
  form?: FormConfig;
  onForm: (form?: FormConfig) => void;
  // 채팅에서 폼을 요청해 열었으면 그 글로 바로 만든다.
  request: string;
  // 만들기 시작했으니 화면을 다시 열어도 또 만들지 않는다.
  onAsked: () => void;
  locked: boolean;
  onSave: (spec: Spec) => void;
  onBack: () => void;
  onExpired: () => void;
}) {
  const title = useTitle(),
    pop = useRef<HTMLDialogElement>(null),
    // 화면을 떠난 뒤에 온 답으로 그사이 고친 폼을 덮어쓰지 않는다.
    here = useRef(true);
  const [text, setText] = useState(request),
    [asking, ask] = useState(false),
    [said, say] = useState(""),
    // 확인하기 전에는 모른다.
    [open, setOpen] = useState<boolean>(),
    [switching, setSwitching] = useState(false);
  const clean = form && tidy(form),
    problem = !clean
      ? ""
      : full(spec)
        ? "페이지가 가득 차서 신청 버튼을 넣을 수 없어요. 내용을 하나 지운 뒤 넣어 주세요."
        : problemOf(clean),
    // 글 블록 페이지에서 신청 버튼만 지웠으면 같은 폼을 다시 넣어 버튼을 되살린다.
    missing = !!spec.form && !opens(spec),
    changed =
      (missing && !isSections(spec)) ||
      JSON.stringify(clean) !== JSON.stringify(spec.form && tidy(spec.form));

  function failed(e: unknown, message: string) {
    if (!here.current) return;
    if (statusOf(e) === 401) onExpired();
    else say(message);
  }
  async function propose(words: string) {
    // AI가 읽지 못하는 폼이면 새로 만든 폼이 덮어쓴다. 먼저 고치게 한다.
    if (clean && problemOf(clean))
      return say("지금 폼의 빈 곳이나 잘못된 곳을 먼저 고친 뒤 다시 요청해 주세요.");
    ask(true);
    say("");
    try {
      const made = await proposeForm(site, words, clean ? { ...spec, form: clean } : spec);
      if (!here.current) return;
      if (made.form) onForm(made.form);
      say(made.reason ?? "폼을 만들었어요. 항목을 확인하고 ‘페이지에 넣기’를 눌러 주세요.");
      setText("");
    } catch (e) {
      failed(
        e,
        statusOf(e) === 429
          ? "지금은 요청이 많거나 오늘 쓸 수 있는 횟수를 다 썼어요. 아래에서 직접 만들 수 있어요."
          : "폼을 만들지 못했어요. 다시 요청하거나 직접 만들어 주세요.",
      );
    } finally {
      ask(false);
    }
  }
  useEffect(() => {
    takesForms(site).then(setOpen, (e) =>
      failed(e, "신청을 받고 있는지 확인하지 못했어요. 새로고침해 주세요."),
    );
    here.current = true;
    return () => void (here.current = false);
  }, []);
  // 이 화면을 연 채로 채팅에서 다시 요청해도 만든다.
  useEffect(() => {
    if (!request) return;
    onAsked();
    setText(request);
    if (!asking) void propose(request);
  }, [request]);
  async function toggle(on: boolean) {
    setSwitching(true);
    say("");
    try {
      setOpen(await setTakesForms(site, on));
    } catch (e) {
      const code = statusOf(e), detail = detailOf(e);
      failed(
        e,
        code === 503 && detail === "FORMS_PUBLISH_FAILED"
          ? "공개 주소를 업데이트하지 못했어요. 잠시 후 다시 시도해 주세요."
          : code === 503 && detail === "EDGE_RECOVERY_REQUIRED"
            ? on
              ? "공개 주소 상태를 확인하지 못했어요. 잠시 후 다시 확인해 주세요."
              : "신청 받기는 껐지만 공개 주소 확인이 필요해요. 잠시 후 다시 확인해 주세요."
            : code === 503
              ? "아직 이 서비스에서 신청 받기를 켤 수 없어요. 폼은 페이지에 넣어 둘 수 있어요."
              : "설정을 바꾸지 못했어요. 지금 설정을 확인해 주세요.",
      );
      // 저장된 뒤 응답만 끊겼을 수 있어 서버의 지금 값을 보여준다.
      await takesForms(site).then(setOpen, () => setOpen(undefined));
    } finally {
      setSwitching(false);
    }
  }
  const set = (change: Partial<FormConfig>) => form && onForm({ ...form, ...change });
  const setField = (at: number, change: Partial<Field>) =>
    form &&
    set({ fields: form.fields.map((f, i) => (i === at ? { ...f, ...change } : f)) });
  const line = (
    label: string,
    key: "title" | "purpose" | "submitLabel" | "doneMessage",
    max: number,
  ) => (
    <label className="g-form-line">
      {label}
      <input
        value={form![key]}
        maxLength={max}
        onChange={(e) => set({ [key]: plain(e.target.value) })}
      />
    </label>
  );
  return (
    <div className="g-pub g-form">
      <h1 ref={title} tabIndex={-1}>
        신청 받기
      </h1>
      <p>문의, 상담, 견적, 참가 신청을 받을 폼을 만들어요.</p>
      <form
        className="g-form-ask"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim() && !asking) void propose(text.trim());
        }}
      >
        <label className="g-form-line">
          {form ? "AI에게 바꿔 달라고 하기" : "어떤 신청을 받을까요?"}
          <textarea
            rows={2}
            maxLength={2000}
            value={text}
            disabled={asking}
            placeholder="예: 연락처와 원하는 날짜를 받는 상담 신청"
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        <button className="g-btn g-btn--md" disabled={asking || !text.trim()}>
          {asking ? "만드는 중…" : "AI로 만들기"}
        </button>
        {!form && (
          <button
            type="button"
            className="g-btn g-btn--md"
            disabled={asking}
            onClick={() => onForm(BLANK)}
          >
            직접 만들기
          </button>
        )}
      </form>
      <p className="g-form-said" role="status">
        {said}
      </p>
      {form && (
        // AI가 쓰는 동안 고친 내용은 답이 오면 사라지므로 잠근다.
        <fieldset disabled={asking || locked}>
          <h2>방문자에게 보이는 글</h2>
          {line("폼 제목", "title", 40)}
          {line("수집 목적", "purpose", 100)}
          {line("버튼 글", "submitLabel", 20)}
          {line("접수한 뒤 안내", "doneMessage", 200)}
          <h2>받을 항목</h2>
          <ul className="g-form-fields">
            {form.fields.map((f, i) => (
              <li key={f.id}>
                <input
                  aria-label={`${i + 1}번 항목 이름`}
                  value={f.label}
                  maxLength={40}
                  onChange={(e) => setField(i, { label: plain(e.target.value) })}
                />
                <select
                  aria-label={`${i + 1}번 항목 형식`}
                  value={f.type}
                  onChange={(e) =>
                    setField(i, { type: e.target.value as Field["type"] })
                  }
                >
                  {TYPES.map(([type, name]) => (
                    <option key={type} value={type}>
                      {name}
                    </option>
                  ))}
                </select>
                <label>
                  <input
                    type="checkbox"
                    checked={f.required}
                    onChange={(e) => setField(i, { required: e.target.checked })}
                  />
                  필수
                </label>
                <button
                  type="button"
                  aria-label={`${f.label || i + 1 + "번 항목"} 지우기`}
                  onClick={() =>
                    set({ fields: form.fields.filter((_, at) => at !== i) })
                  }
                >
                  ✕
                </button>
                {f.type === "choice" && (
                  <textarea
                    aria-label={`${i + 1}번 항목 보기`}
                    rows={3}
                    placeholder="보기를 한 줄에 하나씩 적어 주세요"
                    value={(f.options ?? []).join("\n")}
                    onChange={(e) =>
                      setField(i, { options: plain(e.target.value).split("\n") })
                    }
                  />
                )}
              </li>
            ))}
          </ul>
          {form.fields.length < 10 && (
            <button
              type="button"
              className="g-btn g-btn--md"
              onClick={() => {
                let n = form.fields.length + 1;
                while (form.fields.some((f) => f.id === "q" + n)) n++;
                set({
                  fields: [
                    ...form.fields,
                    { id: "q" + n, type: "text", label: "", required: false },
                  ],
                });
              }}
            >
              항목 더하기
            </button>
          )}
          {problem && (
            <p className="g-pub-notice" role="alert">
              {problem}
            </p>
          )}
          {missing && !problem && (
            <p className="g-pub-notice">
              {isSections(spec)
                ? "페이지에 신청 버튼이 없어요. 채팅으로 버튼을 넣어 달라고 해주세요."
                : "페이지에 신청 버튼이 없어요. ‘페이지에 넣기’를 누르면 다시 넣어요."}
            </p>
          )}
          <div className="g-pub-acts">
            <button
              type="button"
              className="g-btn g-btn--xl g-btn--primary"
              disabled={!!problem || !changed}
              onClick={() => {
                onSave(withForm(spec, clean));
                onForm(undefined);
                say("페이지에 넣었어요. 공개하면 방문자에게 보여요.");
              }}
            >
              {changed ? "페이지에 넣기" : "페이지에 넣었어요"}
            </button>
            <button
              type="button"
              className="g-btn g-btn--xl"
              disabled={!!problem}
              onClick={() => pop.current?.showModal()}
            >
              신청해 보기
            </button>
          </div>
          {spec.form && (
            <div className="g-pub-down">
              <button
                type="button"
                onClick={() => {
                  const next = withForm(spec);
                  // 페이지에는 내용이 하나는 있어야 한다. 비우면 서버가 저장하지 않는다.
                  if (!isSections(next) && !next.blocks.length)
                    return say("신청 버튼만 남아 있어 폼을 뺄 수 없어요. 다른 내용을 먼저 넣어 주세요.");
                  onSave(next);
                  onForm(undefined);
                  say("페이지에서 폼을 뺐어요. 공개 중인 페이지는 다시 공개해야 바뀌어요.");
                }}
              >
                페이지에서 폼 빼기
              </button>
            </div>
          )}
        </fieldset>
      )}
      <label className="g-switch">
        <span>
          <b>신청 접수</b>
          <small id="g-form-why">
            공개한 페이지의 폼으로 받아요. 끄면 바로 멈추고 받은 신청은 남아요.
            <br />
            받은 신청은 계정의 신청 목록에서 확인할 수 있어요.
          </small>
        </span>
        <input
          type="checkbox"
          role="switch"
          aria-label="신청 접수"
          aria-describedby="g-form-why"
          checked={!!open}
          disabled={open === undefined || switching}
          onChange={(e) => void toggle(e.target.checked)}
        />
      </label>
      <div className="g-pub-acts">
        <button type="button" className="g-btn g-btn--xl" onClick={onBack}>
          편집 화면으로 가기
        </button>
      </div>
      {clean && !problem && (
        <Apply
          pop={pop}
          form={clean}
          version=""
          color={spec.brandColor}
          note="체험이에요. 입력한 내용은 저장하거나 보내지 않아요."
          send={({ answers, consent }) => tryForm(site, { form: clean, answers, consent })}
          renew={async () => false}
        />
      )}
    </div>
  );
}

// 서버가 받지 않는 꺾쇠를 빼고, 표에서 붙여 넣은 탭 같은 제어문자는 빈칸으로 바꾼다. 줄바꿈은 보기를 나눈다.
export const plain = (text: string) =>
  text.replace(/[<>]/g, "").replace(/[\x00-\x09\x0b-\x1f\x7f]/g, " ");
