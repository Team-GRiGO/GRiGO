import { FormEvent, useEffect, useRef, useState } from "react";
import { moment, when } from "@grigo/renderer";
import {
  bookingRecords,
  bookingSessions,
  addressOf,
  cancelBooking,
  detailOf,
  domainPublishing,
  isOpen,
  proposeSessions,
  saveSession,
  setOpen,
  statusOf,
  type BookingRecord,
  type BookingSession,
  type ProposedSession,
  type SessionInput,
  type VisitorSwitch,
} from "./api";
import { Confirm } from "./confirm";
import { plain } from "./forms";
import { useTitle } from "./publish";

// 입력칸(datetime-local)의 값은 한국 시간이다.
const toInput = (at: string) =>
  new Date(Date.parse(at) + 9 * 3600_000).toISOString().slice(0, 16);
const fromInput = (at: string) => at + ":00+09:00";
// 비어 있는 마감과 취소 기한은 시작 시각과 같다는 뜻이다.
const BLANK = {
  title: "",
  startsAt: "",
  endsAt: "",
  closesAt: "",
  cancelUntil: "",
  capacity: "8",
  open: true,
};
// offer가 있으면 AI가 제안했고 아직 저장하지 않은 회차다. 다시 보내도 하나만 생기게 하는 번호로도 쓴다.
type Draft = typeof BLANK & { sessionId?: string; booked?: number; offer?: string };
// 제목과 시작 시각이 같으면 같은 회차로 본다.
const keyOf = (d: Draft) => d.title.trim() + d.startsAt;
const keysOf = (sessions: BookingSession[]) => new Set(sessions.map((s) => s.title + toInput(s.startsAt)));
const offerOf = (s: ProposedSession): Draft => ({
  title: s.title,
  startsAt: toInput(s.startsAt),
  endsAt: s.endsAt ? toInput(s.endsAt) : "",
  closesAt: s.closesAt ? toInput(s.closesAt) : "",
  cancelUntil: s.cancelUntil ? toInput(s.cancelUntil) : "",
  capacity: s.capacity ? String(s.capacity) : "",
  open: true,
  offer: crypto.randomUUID(),
});
// 한 번에 채운 시각이 시작보다 늦지 않으면 비워 둔다. 다음 날로 넘기면 하루 가까운 회차가 모르게 생긴다.
const endAt = (startsAt: string, time: string) =>
  time > startsAt.slice(11, 16) ? startsAt.slice(0, 11) + time : "";
const draftOf = (s: BookingSession): Draft => ({
  ...s,
  startsAt: toInput(s.startsAt),
  endsAt: toInput(s.endsAt),
  closesAt: s.closesAt === s.startsAt ? "" : toInput(s.closesAt),
  cancelUntil: s.cancelUntil === s.startsAt ? "" : toInput(s.cancelUntil),
  capacity: String(s.capacity),
});
const inputOf = (d: Draft, old?: BookingSession): SessionInput => {
  // 입력칸에는 초가 없다. 바꾸지 않은 시각은 저장된 값을 그대로 보낸다.
  const at = (key: "startsAt" | "endsAt" | "closesAt" | "cancelUntil") =>
    old && toInput(old[key]) === d[key] ? old[key] : fromInput(d[key]);
  return {
    title: d.title.trim(),
    startsAt: at("startsAt"),
    endsAt: at("endsAt"),
    ...(d.closesAt && { closesAt: at("closesAt") }),
    ...(d.cancelUntil && { cancelUntil: at("cancelUntil") }),
    capacity: Number(d.capacity),
    open: d.open,
  };
};
const REASONS: Record<string, string> = {
  LOGIN_CLOSED: "먼저 방문자 로그인을 켜 주세요. 로그인한 방문자만 예약할 수 있어요.",
  BOOKING_NEEDS_LOGIN:
    "예약을 받고 있거나 앞으로의 예약이 남아 있어 로그인을 끌 수 없어요. 방문자가 예약을 확인하고 취소할 때 필요해요.",
  CAPACITY_BELOW_BOOKED: "이미 예약한 사람보다 정원을 적게 줄일 수 없어요.",
  SESSION_BOOKED: "그사이 예약이 들어와 제목과 시간, 취소 기한은 바꿀 수 없어요.",
  SESSION_STARTED: "이미 시작한 예약은 취소할 수 없어요.",
  SESSION_LIMIT: "앞으로의 회차는 200개까지 만들 수 있어요.",
};
const WRONG_TIMES =
  "시간을 확인해 주세요. 지난 시각은 쓸 수 없고, 끝나는 시간은 시작보다 늦어야 해요. 예약 마감과 취소 기한은 시작보다 늦을 수 없어요.";

// 예약을 켜고 끄고, 회차와 예약한 사람을 보는 화면. 공개와 상관없이 바로 바뀐다.
export function BookingSetup({
  site,
  onBack,
  onExpired,
}: {
  site: string;
  onBack: () => void;
  onExpired: () => void;
}) {
  const title = useTitle(),
    // 화면을 떠난 뒤에 온 답은 버린다.
    here = useRef(true),
    form = useRef<HTMLFormElement>(null);
  // 확인하기 전에는 undefined
  const [login, setLogin] = useState<boolean>(),
    [taking, setTaking] = useState<boolean>(),
    [sessions, setSessions] = useState<BookingSession[]>(),
    [records, setRecords] = useState<BookingRecord[]>(),
    [next, setNext] = useState<string | null>(null);
  const [typed, setDraft] = useState<Draft>(),
    [busy, lock] = useState(false),
    [said, say] = useState("");
  // 예약한 사람이 있으면 잠근 칸은 저장된 값이다. 고치는 사이에 예약이 들어와도 그렇다.
  const old = sessions?.find((s) => s.sessionId === typed?.sessionId),
    fixed = !!old?.booked;
  const draft: Draft | undefined =
    typed && old && fixed
      ? { ...draftOf(old), capacity: typed.capacity, closesAt: typed.closesAt, open: typed.open }
      : typed;
  const [words, setWords] = useState(""),
    [asking, wait] = useState(false),
    [offers, setOffers] = useState<Draft[]>([]),
    // AI에게 말하지 않아 비어 있는 값을 한꺼번에 채운다.
    [rest, setRest] = useState({ title: "", end: "", capacity: "" });
  const filled = offers.map((o) => ({
    ...o,
    title: o.title || rest.title.trim(),
    endsAt: o.endsAt || (rest.end && endAt(o.startsAt, rest.end)),
    capacity: o.capacity || rest.capacity,
  }));
  // 취소할지 묻고 있는 예약
  const [leaving, ask] = useState<BookingRecord>(),
    pop = useRef<HTMLDialogElement>(null);
  // 응답을 받지 못해 같은 내용을 다시 보내면 회차가 하나만 생기게 같은 번호를 쓴다.
  const last = useRef({ key: "", body: "" });

  function failed(e: unknown, message: string) {
    if (!here.current) return;
    if (statusOf(e) === 401) onExpired();
    else say(REASONS[detailOf(e)] ?? message);
  }
  async function load() {
    try {
      const [l, t, s, r] = await Promise.all([
        isOpen(site, "customers"),
        isOpen(site, "booking"),
        bookingSessions(site),
        bookingRecords(site),
      ]);
      if (!here.current) return;
      setLogin(l);
      setTaking(t);
      setSessions(s);
      setRecords(r.items);
      setNext(r.next);
      return s;
    } catch (e) {
      failed(e, "예약 정보를 불러오지 못했어요. 새로고침해 주세요.");
    }
  }
  useEffect(() => {
    here.current = true;
    void load();
    return () => void (here.current = false);
  }, []);
  useEffect(() => {
    if (draft) form.current?.querySelector<HTMLElement>("input:enabled")?.focus();
  }, [draft?.sessionId, draft?.offer, !draft]);

  async function toggle(what: VisitorSwitch, on: boolean) {
    lock(true);
    say("");
    try {
      await setOpen(site, what, on);
    } catch (e) {
      failed(
        e,
        statusOf(e) === 503
          ? "아직 이 서비스에서 켤 수 없어요. 회차는 미리 만들어 둘 수 있어요."
          : statusOf(e) === 403
            ? "이 사이트의 방문자 로그인은 바꿀 수 없어요."
            : "설정을 바꾸지 못했어요. 지금 설정을 확인해 주세요.",
      );
    }
    // 저장된 뒤 응답만 끊겼을 수 있어 늘 서버의 지금 값을 보여준다.
    await load();
    lock(false);
  }
  async function save(d: Draft, message: string) {
    const input = inputOf(d, old);
    const body = JSON.stringify([d.sessionId, input]);
    if (last.current.body !== body) last.current = { key: crypto.randomUUID(), body };
    lock(true);
    say("");
    try {
      await saveSession(site, input, last.current.key, d.sessionId);
      last.current = { key: "", body: "" };
      if (!here.current) return;
      setDraft(undefined);
      say(message);
      await load();
    } catch (e) {
      failed(
        e,
        statusOf(e) === 422
          ? WRONG_TIMES
          : "저장됐는지 확인하지 못했어요. 목록에 없으면 그대로 다시 저장해 주세요.",
      );
      // 저장된 뒤 응답만 끊겼을 수 있고, 예약이 들어와 거절됐으면 잠글 칸이 달라진다.
      if (statusOf(e) !== 422 && statusOf(e) !== 401) await load();
    } finally {
      lock(false);
    }
  }
  async function propose() {
    lock(true);
    wait(true);
    say("");
    try {
      const made = await proposeSessions(site, words.trim());
      if (!here.current) return;
      // 이미 있는 회차를 또 넣지 않게 한다.
      const known = keysOf(sessions ?? []);
      const fresh = made.sessions.map(offerOf).filter((o) => !known.has(keyOf(o)));
      const twice = made.sessions.length - fresh.length;
      // 만들지 못했으면 확인하던 목록을 지우지 않는다.
      if (fresh.length) {
        setOffers(fresh);
        // 고치던 제안은 사라졌다.
        setDraft((d) => (d?.offer ? undefined : d));
        setRest({ title: "", end: "", capacity: "" });
        setWords("");
      }
      say(
        [
          fresh.length && `시간 ${fresh.length}개를 만들었어요. 아래에서 확인하고 넣어 주세요.`,
          twice && `이미 있는 시간 ${twice}개는 뺐어요.`,
          made.reason,
        ]
          .filter(Boolean)
          .join("\n"),
      );
    } catch (e) {
      failed(
        e,
        statusOf(e) === 429
          ? "지금은 요청이 많거나 오늘 쓸 수 있는 횟수를 다 썼어요. 아래에서 직접 더할 수 있어요."
          : "시간을 만들지 못했어요. 다시 요청하거나 직접 더해 주세요.",
      );
    } finally {
      wait(false);
      lock(false);
    }
  }
  async function add() {
    if (filled.some((o) => !o.endsAt)) {
      say("끝나는 시각이 시작보다 늦지 않은 시간이 있어요. 비어 있는 시간은 고치기에서 끝나는 날짜와 시각을 적어 주세요.");
      return;
    }
    lock(true);
    say("");
    let fresh: typeof filled;
    try {
      // 제목을 채우거나 고친 뒤에야 이미 있는 회차와 같아질 수 있어, 넣기 직전에 서버의 목록과 견준다.
      const known = keysOf(await bookingSessions(site));
      fresh = filled.filter((o) => !known.has(keyOf(o)) && known.add(keyOf(o)));
    } catch (e) {
      failed(e, "이미 있는 시간을 확인하지 못해 아직 넣지 않았어요. 다시 눌러 주세요.");
      lock(false);
      return;
    }
    if (!here.current) return;
    setOffers(fresh);
    const total = fresh.length;
    let error: unknown;
    try {
      for (const o of fresh) {
        await saveSession(site, inputOf(o), o.offer!);
        if (!here.current) return;
        setOffers((now) => now.filter((n) => n.offer !== o.offer));
        fresh = fresh.filter((n) => n !== o);
      }
    } catch (e) {
      error = e;
    }
    // 저장된 뒤 응답만 끊긴 회차도 남은 제안에서 뺀다.
    const saved = keysOf((statusOf(error) !== 401 && (await load())) || []);
    if (!here.current) return;
    const left = error ? fresh.filter((o) => !saved.has(keyOf(o))) : [];
    setOffers(left);
    lock(false);
    if (!left.length) {
      const twice = filled.length - total;
      say([total && `시간 ${total}개를 넣었어요.`, twice && `이미 있는 시간 ${twice}개는 뺐어요.`].filter(Boolean).join("\n"));
      return;
    }
    const so = `${total - left.length}개를 넣고 ${left.length}개가 남았어요.`;
    failed(
      error,
      statusOf(error) === 422
        ? `${so} 맨 위 시간의 시작과 끝, 마감을 고친 뒤 다시 눌러 주세요.`
        : `${so} 다시 누르면 남은 것만 넣어요.`,
    );
  }
  async function drop(b: BookingRecord) {
    lock(true);
    say("");
    try {
      const done = await cancelBooking(site, b.bookingId);
      if (!here.current) return;
      say(
        done.cancelledBy === "founder"
          ? `${b.name}님의 예약을 취소했어요. 예약한 사람에게 직접 알려 주세요.`
          : `${b.name}님이 먼저 취소한 예약이에요.`,
      );
    } catch (e) {
      failed(e, "취소됐는지 확인하지 못했어요. 아래 목록을 확인해 주세요.");
    }
    pop.current?.close();
    // 정원에 남은 자리도 달라진다.
    if (here.current) await load();
    lock(false);
  }
  async function more() {
    lock(true);
    try {
      const r = await bookingRecords(site, next!);
      setRecords((now) => [...(now ?? []), ...r.items]);
      setNext(r.next);
    } catch (e) {
      failed(e, "예약을 더 불러오지 못했어요. 다시 눌러 주세요.");
    } finally {
      lock(false);
    }
  }

  const line = (
    label: string,
    key: "title" | "startsAt" | "endsAt" | "closesAt" | "cancelUntil" | "capacity",
    props: React.InputHTMLAttributes<HTMLInputElement>,
  ) => (
    <label className="g-form-line">
      {label}
      <input
        value={draft![key]}
        onChange={(e) => setDraft({ ...draft!, [key]: e.target.value })}
        {...props}
      />
    </label>
  );
  const flip = (what: VisitorSwitch, name: string, about: string, on?: boolean, off = false) => (
    <label className="g-switch">
      <span>
        <b>{name}</b>
        <small id={"g-book-" + what}>{about}</small>
      </span>
      <input
        type="checkbox"
        role="switch"
        aria-label={name}
        aria-describedby={"g-book-" + what}
        checked={!!on}
        disabled={on === undefined || busy || off}
        onChange={(e) => void toggle(what, e.target.checked)}
      />
    </label>
  );
  return (
    <div className="g-pub g-form">
      <h1 ref={title} tabIndex={-1}>
        예약 받기
      </h1>
      <p>수업, 행사, 체험처럼 시간과 정원이 정해진 예약을 받아요.</p>
      {flip(
        "customers",
        "방문자 로그인",
        "공개한 페이지 맨 위에 로그인 버튼이 생겨요. 예약을 받으려면 켜야 해요.",
        login,
      )}
      {flip(
        "booking",
        "예약 접수",
        "켜면 공개한 페이지에 예약하기 버튼이 바로 보여요. 꺼도 받은 예약은 남아요.",
        taking,
        !login && !taking,
      )}
      {domainPublishing && (
        <p>
          이름.grigo.site 주소에서는 예약을 받을 수 없어요. 예약을 받으려면 접수용 주소를 공유해 주세요.{" "}
          <a href={addressOf(site)} target="_blank" rel="noopener noreferrer">{addressOf(site)}</a>
        </p>
      )}
      <p className="g-form-said" role="status">
        {said}
      </p>

      <h2>예약할 수 있는 시간</h2>
      <form
        className="g-form-ask"
        onSubmit={(e) => {
          e.preventDefault();
          if (words.trim() && !busy) void propose();
        }}
      >
        <label className="g-form-line">
          AI에게 시간을 말해 주세요
          <textarea
            rows={2}
            maxLength={2000}
            value={words}
            disabled={asking}
            placeholder="예: 1월 매주 토요일 오전 10시부터 2시간 도자기 수업, 정원 8명"
            onChange={(e) => setWords(e.target.value)}
          />
        </label>
        <button className="g-btn g-btn--md" disabled={busy || !sessions || !words.trim()}>
          {asking ? "만드는 중…" : "AI로 만들기"}
        </button>
      </form>
      {offers.length > 0 && (
        <form
          aria-label="AI가 만든 시간"
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
        >
          <fieldset disabled={busy || !!draft}>
            <h2>AI가 만든 시간</h2>
            <p>아직 저장하지 않았어요. 넣은 시간은 지울 수 없고 예약만 멈출 수 있으니 확인해 주세요.</p>
            <ul className="g-book-list">
              {offers.map((o, i) => {
                const at = when(fromInput(o.startsAt), fromInput(filled[i].endsAt || o.startsAt));
                const time = filled[i].endsAt ? at : at.split("~")[0];
                const name = filled[i].title || "제목 없음";
                return (
                  <li key={o.offer}>
                    <div>
                      <b>{name}</b>
                      <span>{time}</span>
                      <small>
                        정원 {filled[i].capacity ? filled[i].capacity + "명" : "비어 있음"}
                        {!filled[i].endsAt && " · 끝나는 시각 비어 있음"}
                        {o.closesAt && ` · ${moment(fromInput(o.closesAt))} 예약 마감`}
                        {o.cancelUntil && ` · ${moment(fromInput(o.cancelUntil))}까지 취소`}
                      </small>
                    </div>
                    <button
                      type="button"
                      className="g-btn g-btn--md"
                      aria-label={`${name} ${time} 제안 고치기`}
                      onClick={() => setDraft(filled[i])}
                    >
                      고치기
                    </button>
                    <button
                      type="button"
                      className="g-btn g-btn--md"
                      aria-label={`${name} ${time} 제안 빼기`}
                      onClick={() => setOffers(offers.filter((x) => x !== o))}
                    >
                      빼기
                    </button>
                  </li>
                );
              })}
            </ul>
            {offers.some((o) => !o.title) && (
              <label className="g-form-line">
                비어 있는 제목
                <input
                  value={rest.title}
                  required
                  maxLength={60}
                  placeholder="예: 도자기 원데이 클래스"
                  onChange={(e) => setRest({ ...rest, title: plain(e.target.value) })}
                />
              </label>
            )}
            {offers.some((o) => !o.endsAt) && (
              <label className="g-form-line">
                비어 있는 끝나는 시각
                <input
                  type="time"
                  value={rest.end}
                  required
                  onChange={(e) => setRest({ ...rest, end: e.target.value })}
                />
              </label>
            )}
            {offers.some((o) => !o.capacity) && (
              <label className="g-form-line">
                비어 있는 정원
                <input
                  type="number"
                  value={rest.capacity}
                  required
                  min={1}
                  max={1000}
                  step={1}
                  onChange={(e) => setRest({ ...rest, capacity: e.target.value })}
                />
              </label>
            )}
            <div className="g-pub-acts">
              <button className="g-btn g-btn--xl g-btn--primary">
                {busy && !asking ? "넣는 중…" : `${offers.length}개 넣기`}
              </button>
              <button type="button" className="g-btn g-btn--xl" onClick={() => setOffers([])}>
                모두 지우기
              </button>
            </div>
          </fieldset>
        </form>
      )}
      {sessions && !sessions.length && !draft && (
        <p>아직 만든 시간이 없어요. 첫 시간을 더해 주세요.</p>
      )}
      {!!sessions?.length && <ul className="g-book-list">
        {sessions.map((s) => (
          <li key={s.sessionId}>
            <div>
              <b>{s.title}</b>
              <span>{when(s.startsAt, s.endsAt)}</span>
              <small>
                예약 {s.booked}명 / 정원 {s.capacity}명{!s.open && " · 예약 멈춤"}
              </small>
            </div>
            <button
              type="button"
              className="g-btn g-btn--md"
              aria-label={`${s.title} ${when(s.startsAt, s.endsAt)} 고치기`}
              disabled={busy}
              onClick={() => setDraft(draftOf(s))}
            >
              고치기
            </button>
          </li>
        ))}
      </ul>}
      {draft ? (
        <form
          ref={form}
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            if (draft.offer) {
              // 내용이 달라졌으니 번호도 바꾼다.
              const next = { ...draft, offer: crypto.randomUUID() };
              setOffers(offers.map((o) => (o.offer === draft.offer ? next : o)));
              setDraft(undefined);
              return;
            }
            void save(draft, draft.sessionId ? "시간을 고쳤어요." : "시간을 더했어요.");
          }}
        >
          <fieldset disabled={busy}>
            <h2>{draft.offer ? "AI가 만든 시간 고치기" : draft.sessionId ? "시간 고치기" : "새 시간"}</h2>
            {fixed && <p>예약한 사람이 있어 제목과 시간, 취소 기한은 바꿀 수 없어요.</p>}
            {line("제목", "title", {
              required: true,
              maxLength: 60,
              disabled: fixed,
              placeholder: "예: 도자기 원데이 클래스",
              onChange: (e) => setDraft({ ...draft, title: plain(e.target.value) }),
            })}
            {line("시작", "startsAt", { type: "datetime-local", required: true, disabled: fixed })}
            {line("끝", "endsAt", {
              type: "datetime-local",
              required: true,
              disabled: fixed,
              min: draft.startsAt,
            })}
            {line("정원", "capacity", { type: "number", required: true, min: 1, max: 1000, step: 1 })}
            {line("예약 마감 (비우면 시작할 때까지)", "closesAt", {
              type: "datetime-local",
              max: draft.startsAt,
            })}
            {line("취소 기한 (비우면 시작할 때까지)", "cancelUntil", {
              type: "datetime-local",
              max: draft.startsAt,
              disabled: fixed,
            })}
            <label className="g-book-check">
              <input
                type="checkbox"
                checked={draft.open}
                onChange={(e) => setDraft({ ...draft, open: e.target.checked })}
              />
              이 시간의 예약 받기
            </label>
            <div className="g-pub-acts">
              <button className="g-btn g-btn--xl g-btn--primary">
                {draft.offer ? "고치기 마치기" : busy ? "저장하는 중…" : "저장하기"}
              </button>
              <button
                type="button"
                className="g-btn g-btn--xl"
                onClick={() => {
                  setDraft(undefined);
                  say("");
                }}
              >
                닫기
              </button>
            </div>
          </fieldset>
        </form>
      ) : (
        <button
          type="button"
          className="g-btn g-btn--md"
          disabled={!sessions || busy}
          onClick={() => setDraft(BLANK)}
        >
          시간 더하기
        </button>
      )}

      <h2>예약한 사람</h2>
      {records && !records.length && <p>아직 받은 예약이 없어요.</p>}
      {!!records?.length && <ul className="g-book-list">
        {records.map((b) => (
          <li key={b.bookingId}>
            <div>
              <b>
                {b.name}
                {b.status === "cancelled" &&
                  (b.cancelledBy === "founder" ? " · 내가 취소함" : " · 예약자가 취소함")}
              </b>
              <span>{b.phone}</span>
              <small>
                {b.title} · {when(b.startsAt, b.endsAt)}
              </small>
            </div>
            {b.status === "confirmed" && Date.parse(b.startsAt) > Date.now() && (
              <button
                type="button"
                className="g-btn g-btn--md"
                disabled={busy}
                aria-label={`${b.name} ${b.title} ${when(b.startsAt, b.endsAt)} 예약 취소`}
                onClick={() => {
                  ask(b);
                  pop.current?.showModal();
                }}
              >
                예약 취소
              </button>
            )}
          </li>
        ))}
      </ul>}
      {next && (
        <button type="button" className="g-btn g-btn--md" disabled={busy} onClick={() => void more()}>
          더 보기
        </button>
      )}
      <Confirm
        pop={pop}
        title="예약을 취소할까요?"
        cancel="그대로 두기"
        action={busy ? "취소하는 중…" : "예약 취소하기"}
        onAction={() => leaving && void drop(leaving)}
        busy={busy}
      >
        {leaving && (
          <p>
            {leaving.name}님 · {leaving.title} · {when(leaving.startsAt, leaving.endsAt)}
            <br />
            취소하면 되돌릴 수 없어요. 예약한 사람에게 알림이 가지 않으니 직접 알려 주세요.
          </p>
        )}
      </Confirm>
      <div className="g-pub-acts">
        <button type="button" className="g-btn g-btn--xl" onClick={onBack}>
          편집 화면으로 가기
        </button>
      </div>
    </div>
  );
}
