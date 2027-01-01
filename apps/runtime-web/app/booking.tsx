import { RefObject, useEffect, useId, useRef, useState } from "react";
import { Apply, when } from "@grigo/renderer";

type Session = {
  sessionId: string;
  sessionVersion: string;
  title: string;
  startsAt: string;
  endsAt: string;
  left: number;
};
type Mine = { sessionId: string; status: string; name: string; phone: string };
// 로그인하러 다녀온 뒤 예약 창을 다시 연다. 값은 사이트 번호다.
const BACK = "grigo-booking";
// 서버의 packages/booking.py CONTACT와 같은 항목이다.
const FIELDS = [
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
  loginPop,
}: {
  api: string;
  site: string;
  color?: string;
  // 예약하기를 누른 횟수. 누를 때마다 새로 읽고 연다.
  asked: number;
  loginPop: RefObject<HTMLDialogElement | null>;
}) {
  const id = useId();
  const pop = useRef<HTMLDialogElement>(null),
    form = useRef<HTMLDialogElement>(null);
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
      setMine(own.ok ? (await own.json()).items : undefined);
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
    let back: string | null = null;
    try {
      back = sessionStorage.getItem(BACK);
      sessionStorage.removeItem(BACK);
    } catch {
      // 저장할 수 없는 브라우저에서는 방문자가 다시 누른다.
    }
    // 로그인하지 못하고 돌아왔으면 그 안내를 가리지 않는다.
    const params = new URLSearchParams(location.search);
    if (back === site && !params.has("denied") && !params.has("loginError")) show();
  }, []);
  useEffect(() => {
    if (asked) show();
  }, [asked]);
  useEffect(() => {
    if (chosen) form.current?.showModal();
  }, [chosen]);

  function login() {
    try {
      sessionStorage.setItem(BACK, site);
      // 로그인하러 가지 않고 닫았으면 다음에 저절로 열지 않는다.
      loginPop.current?.addEventListener("close", () => sessionStorage.removeItem(BACK), { once: true });
    } catch {
      // 위와 같다.
    }
    loginPop.current?.showModal();
  }

  const booked = (s: Session) =>
    mine?.some((b) => b.sessionId === s.sessionId && b.status === "confirmed");
  return (
    <>
      <dialog
        ref={pop}
        className="apply"
        aria-labelledby={id}
        style={{ "--apply": color } as React.CSSProperties}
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
                <button type="button" className="apply-send" onClick={login}>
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
          note={when(chosen.startsAt, chosen.endsAt)}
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
