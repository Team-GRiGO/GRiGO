import { RefObject, useEffect, useId, useRef, useState } from "react";
import { actionColors, Apply, moment, when } from "@grigo/renderer";

type Session = {
  sessionId: string;
  sessionVersion: string;
  title: string;
  startsAt: string;
  endsAt: string;
  cancelUntil: string;
  left: number;
};
type Mine = {
  bookingId: string;
  sessionId: string;
  status: "confirmed" | "cancelled";
  cancelledBy: "member" | "founder" | null;
  title: string;
  startsAt: string;
  endsAt: string;
  cancelUntil: string;
  name: string;
  phone: string;
};
// 로그인하러 다녀온 뒤 열려 있던 창을 다시 연다. 값은 사이트 번호이고, 내 예약 창이면 뒤에 MINE을 붙인다.
const BACK = "grigo-booking";
export const MINE = " mine";
export function comeBack(where: string) {
  try {
    sessionStorage.setItem(BACK, where);
  } catch {
    // 저장할 수 없는 브라우저에서는 방문자가 다시 누른다.
  }
}
function cameBack(where: string) {
  try {
    if (sessionStorage.getItem(BACK) !== where) return false;
    sessionStorage.removeItem(BACK);
  } catch {
    return false;
  }
  // 로그인하지 못하고 돌아왔으면 그 안내를 가리지 않는다.
  const params = new URLSearchParams(location.search);
  return !params.has("denied") && !params.has("loginError");
}
// 서버의 packages/booking.py CONTACT와 같은 항목이다. 주문도 같은 항목을 받는다.
export const FIELDS = [
  { id: "name", type: "text" as const, label: "이름", required: true },
  { id: "phone", type: "phone" as const, label: "연락처", required: true },
];
const REFUSED: Record<string, string> = {
  SESSION_FULL: "방금 자리가 모두 찼어요. 창을 닫고 다른 시간을 골라 주세요.",
  SESSION_CLOSED: "이 시간은 예약이 끝났어요. 창을 닫고 다른 시간을 골라 주세요.",
  SESSION_CHANGED: "예약 시간이나 내용이 바뀌었어요. 창을 닫고 확인한 뒤 다시 골라 주세요.",
  ALREADY_BOOKED: "이미 예약한 시간이에요.",
};

// 예약을 받는 사이트의 회차 목록. 하나를 고르면 이름과 연락처를 받는 창을 그 위에 연다.
export function Booking({
  api,
  site,
  color = "#17181c",
  asked,
  pop,
  onLogin,
}: {
  api: string;
  site: string;
  color?: string;
  // 예약하기를 누른 횟수. 누를 때마다 새로 읽고 연다.
  asked: number;
  pop: RefObject<HTMLDialogElement | null>;
  onLogin: () => void;
}) {
  const id = useId();
  const form = useRef<HTMLDialogElement>(null);
  const [state, set] = useState<"loading" | "failed" | "closed" | "ready">("loading"),
    [sessions, setSessions] = useState<Session[]>([]),
    // 로그인하지 않았으면 undefined
    [mine, setMine] = useState<Mine[]>(),
    [chosen, choose] = useState<Session>();
  const at = (path: string) => `${api}/sites/${site}/${path}`;

  async function load() {
    try {
      const [offer, own] = await Promise.all([
        fetch(at("booking"), { cache: "no-store" }),
        fetch(at("bookings"), { credentials: "include", cache: "no-store" }),
      ]);
      if (!offer.ok || (!own.ok && own.status !== 401)) throw Error();
      const found: { open: boolean; sessions: Session[] } = await offer.json();
      let bookings: Mine[] | undefined;
      if (own.ok) {
        let page: { items: Mine[]; next: string | null } = await own.json();
        bookings = [...page.items];
        while (page.next) {
          const more = await fetch(at("bookings?before=" + encodeURIComponent(page.next)), {
            credentials: "include", cache: "no-store",
          });
          if (!more.ok) throw Error();
          page = await more.json();
          bookings.push(...page.items);
        }
      }
      setMine(bookings);
      setSessions(found.sessions);
      set(found.open ? "ready" : "closed");
    } catch {
      set("failed");
    }
  }
  function show() {
    set("loading");
    void load();
    if (!pop.current?.open) pop.current?.showModal();
  }
  useEffect(() => {
    if (cameBack(site)) show();
  }, []);
  useEffect(() => {
    if (asked) show();
  }, [asked]);
  useEffect(() => {
    if (chosen) form.current?.showModal();
  }, [chosen]);

  const booked = (s: Session) =>
    mine?.some((b) => b.sessionId === s.sessionId && b.status === "confirmed");
  return (
    <>
      <dialog
        ref={pop}
        className="apply"
        aria-labelledby={id}
        style={actionColors(color)}
      >
        <header>
          <h2 id={id}>예약하기</h2>
          <button type="button" aria-label="닫기" onClick={() => pop.current?.close()}>
            ✕
          </button>
        </header>
        {state === "ready" && sessions.length > 0 ? (
          <>
            {!mine && (
              <div className="booking-login">
                <p className="apply-note">예약하려면 먼저 로그인해 주세요.</p>
                <button type="button" className="apply-send" onClick={onLogin}>
                  로그인하고 예약하기
                </button>
              </div>
            )}
            <ul className="booking-list">
              {sessions.map((s) => (
                <li key={s.sessionId}>
                  <button
                    type="button"
                    disabled={!mine || s.left < 1 || booked(s)}
                    onClick={() => choose({ ...s })}
                  >
                    <b>{s.title}</b>
                    <span>{when(s.startsAt, s.endsAt)}</span>
                    <small>
                      {booked(s) ? "예약했어요" : s.left < 1 ? "마감" : `${s.left}자리 남음`}
                    </small>
                  </button>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <div className="apply-done" role="status">
            <p>
              {state === "loading"
                ? "예약할 수 있는 시간을 불러오고 있어요."
                : state === "failed"
                  ? "예약할 수 있는 시간을 불러오지 못했어요."
                  : state === "closed"
                    ? "지금은 예약을 받지 않아요."
                    : "지금 예약할 수 있는 시간이 없어요."}
            </p>
            {state === "failed" && (
              <button type="button" className="apply-send" onClick={show}>
                다시 불러오기
              </button>
            )}
          </div>
        )}
      </dialog>
      {chosen && (
        <Apply
          key={chosen.sessionId}
          pop={form}
          what="예약"
          done="예약했어요"
          form={{
            title: chosen.title,
            purpose: "예약 확인과 안내",
            submitLabel: "예약하기",
            doneMessage: when(chosen.startsAt, chosen.endsAt),
            fields: FIELDS,
          }}
          version={chosen.sessionVersion}
          color={color}
          note={`${when(chosen.startsAt, chosen.endsAt)} · ${Date.parse(chosen.cancelUntil) <= Date.now()
            ? "지금 예약하면 취소할 수 없어요."
            : `${moment(chosen.cancelUntil)}까지 취소할 수 있어요.`}`}
          // 지난 예약에 적은 값을 채워 둔다. 목록은 최신순이다.
          start={mine?.[0] && { name: mine[0].name, phone: mine[0].phone }}
          send={async ({ answers, consent }, key) => {
            const res = await fetch(at("bookings"), {
              method: "POST",
              credentials: "include",
              headers: { "Content-Type": "application/json", "Idempotency-Key": key },
              body: JSON.stringify({
                sessionId: chosen.sessionId,
                sessionVersion: chosen.sessionVersion,
                answers,
                consent,
              }),
            });
            // 뒤의 목록에 남은 자리와 내 예약을 맞춘다.
            if (res.status !== 422) void load();
            return res;
          }}
          refused={async (res) => {
            if (res.ok && (await res.json()).status !== "confirmed")
              return "이전 예약은 취소됐어요. 다시 예약하려면 내용을 확인하고 동의해 주세요.";
            if (res.status === 401)
              return "로그인이 끝났어요. 창을 닫고 다시 로그인해 주세요.";
            if (res.status === 409)
              return REFUSED[(await res.json()).detail] ?? "예약하지 못했어요. 창을 닫고 다시 골라 주세요.";
          }}
          renew={async () => false}
        />
      )}
    </>
  );
}

// 로그인한 방문자의 예약 목록과 취소. 예약을 그만 받거나 공개를 내린 뒤에도 쓴다.
export function MyBookings({
  api,
  site,
  color = "#17181c",
  asked,
  pop,
  onLogin,
}: {
  api: string;
  site: string;
  color?: string;
  // 내 예약을 누른 횟수
  asked: number;
  pop: RefObject<HTMLDialogElement | null>;
  onLogin: () => void;
}) {
  const id = useId();
  const [state, set] = useState<"loading" | "failed" | "signedOut" | "ready">("loading"),
    [items, setItems] = useState<Mine[]>([]),
    [next, setNext] = useState<string | null>(null),
    // 취소할지 묻고 있는 예약
    [asking, ask] = useState(""),
    [busy, lock] = useState(false),
    [said, say] = useState("");
  const at = `${api}/sites/${site}/bookings`;

  async function load(before = "") {
    try {
      const res = await fetch(at + (before && "?before=" + before), {
        credentials: "include",
        cache: "no-store",
      });
      if (res.status === 401) return set("signedOut");
      if (!res.ok) throw Error();
      const found: { items: Mine[]; next: string | null } = await res.json();
      setItems((now) => (before ? [...now, ...found.items] : found.items));
      setNext(found.next);
      set("ready");
    } catch {
      if (before) say("예약을 더 불러오지 못했어요. 다시 눌러 주세요.");
      else set("failed");
    }
  }
  function show() {
    set("loading");
    ask("");
    say("");
    void load();
    if (!pop.current?.open) pop.current?.showModal();
  }
  async function more() {
    lock(true);
    say("");
    await load(next!);
    lock(false);
  }
  async function cancel(booking: string) {
    lock(true);
    say("");
    try {
      const res = await fetch(`${at}/${booking}/cancel`, { method: "POST", credentials: "include" });
      if (res.status === 401) return set("signedOut");
      if (res.status === 409) say("취소할 수 있는 시간이 지났어요.");
      else if (!res.ok) throw Error();
      else {
        const done: Mine = await res.json();
        setItems((now) => now.map((b) => (b.bookingId === booking ? done : b)));
        say(done.cancelledBy === "founder" ? "이미 사이트에서 취소한 예약이에요." : "예약을 취소했어요.");
      }
    } catch {
      say("취소됐는지 확인하지 못했어요. 다시 눌러도 한 번만 취소돼요.");
    } finally {
      ask("");
      lock(false);
    }
  }
  useEffect(() => {
    if (cameBack(site + MINE)) show();
  }, []);
  useEffect(() => {
    if (asked) show();
  }, [asked]);

  const past = (time: string) => Date.parse(time) <= Date.now();
  const stateOf = (b: Mine) =>
    b.status === "cancelled"
      ? b.cancelledBy === "founder"
        ? "사이트에서 취소했어요"
        : "취소했어요"
      : past(b.startsAt)
        ? "지난 예약이에요"
        : past(b.cancelUntil)
          ? "예약했어요 · 취소할 수 있는 시간이 지났어요"
          : `예약했어요 · ${moment(b.cancelUntil)}까지 취소할 수 있어요`;
  return (
    <dialog
      ref={pop}
      className="apply"
      aria-labelledby={id}
      style={actionColors(color)}
    >
      <header>
        <h2 id={id}>내 예약</h2>
        <button type="button" aria-label="닫기" onClick={() => pop.current?.close()}>
          ✕
        </button>
      </header>
      {state === "signedOut" ? (
        <>
          <p className="apply-note">예약을 보려면 먼저 로그인해 주세요.</p>
          <button type="button" className="apply-send" onClick={onLogin}>
            로그인하고 내 예약 보기
          </button>
        </>
      ) : state === "ready" && items.length > 0 ? (
        <ul className="booking-list">
          {items.map((b) => (
            <li key={b.bookingId} className="booking-mine">
              <b>{b.title}</b>
              <span>{when(b.startsAt, b.endsAt)}</span>
              <small>{stateOf(b)}</small>
              {b.status === "confirmed" && !past(b.cancelUntil) && (
                <div>
                  {asking === b.bookingId ? (
                    <>
                      <p>취소하면 자리가 바로 비어요. 취소할까요?</p>
                      <button type="button" disabled={busy} autoFocus onClick={() => ask("")}>
                        그대로 두기
                      </button>
                      <button type="button" disabled={busy} onClick={() => void cancel(b.bookingId)}>
                        {busy ? "취소하는 중…" : "취소하기"}
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={`${b.title} ${when(b.startsAt, b.endsAt)} 예약 취소`}
                      onClick={() => ask(b.bookingId)}
                    >
                      예약 취소
                    </button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <div className="apply-done" role="status">
          <p>
            {state === "loading"
              ? "내 예약을 불러오고 있어요."
              : state === "failed"
                ? "내 예약을 불러오지 못했어요."
                : "아직 예약이 없어요."}
          </p>
          {state === "failed" && (
            <button type="button" className="apply-send" onClick={show}>
              다시 불러오기
            </button>
          )}
        </div>
      )}
      {state === "ready" && next && (
        <button type="button" className="booking-more" disabled={busy} onClick={() => void more()}>
          더 보기
        </button>
      )}
      <p className="booking-said" role="status">
        {said}
      </p>
    </dialog>
  );
}
