import { useEffect, useRef, useState, type ReactNode } from "react";
import { me, statusOf, submissions, type Founder, bookingRecords, cancelBooking, markSubmission, type BookingRecord, voiceEntries, type VoiceEntry } from "./api";
import { selectedFounder } from "./workspaces";
import { Confirm } from "./confirm";
import "./inbox.css";

const received = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", dateStyle: "medium", timeStyle: "medium",
});

export function Inbox({ founder }: { founder: Founder }) {
  return (
    <>
      <EntryList founder={founder} label="신청" fetchPage={submissions} change={markSubmission}
        render={(item, busy, update) => (
        <details key={item.submissionId}>
          <summary>
            <strong>{item.status === "done" ? "처리함" : "접수됨"}</strong> <time dateTime={item.receivedAt}>{received.format(new Date(item.receivedAt))}</time>
            <span>접수 번호 · {item.submissionId}</span>
          </summary>
          <p>공개본 · {item.releaseId}</p>
          <dl>{item.answers.map(answer => (
            <div key={answer.id}><dt>{answer.label}</dt><dd>{answer.value || "답변 없음"}</dd></div>
          ))}</dl>
          <button type="button" className="g-btn" disabled={busy} onClick={() => update(item)}>
            {item.status === "done" ? "접수됨으로 되돌리기" : "처리함으로 변경"}
          </button>
        </details>
      )} />
      <EntryList founder={founder} label="예약" fetchPage={bookingRecords}
        change={(site, item, signal) => cancelBooking(site, item.bookingId, signal)}
        render={(item, busy, update) => (
          <BookingDetail key={item.bookingId} item={item} busy={busy} update={update} />
        )} />
      <EntryList founder={founder} label="설문·리뷰" fetchPage={voiceEntries} render={voiceDetail} />
    </>
  );
}

type EntryProps<T> = {
  founder: Founder;
  label: string;
  fetchPage: (site: string, before: string | undefined, signal: AbortSignal) =>
    Promise<{ items: T[]; next: string | null }>;
  change?: (site: string, item: T, signal: AbortSignal) => Promise<T>;
  render: (item: T, busy: boolean, update: (item: T) => void) => ReactNode;
};

function EntryList<T>(props: EntryProps<T>) {
  const [open, setOpen] = useState(false);
  return (
    <section className="g-inbox" aria-label={props.label + " 내역"}>
      <button type="button" className="g-btn" aria-expanded={open}
        onClick={() => setOpen(!open)}>{props.label} 목록 {open ? "닫기" : "보기"}</button>
      {open && <Entries {...props} />}
    </section>
  );
}

function Entries<T>({ founder, label, fetchPage, change, render }: EntryProps<T>) {
  const [pages, setPages] = useState<{ items: T[]; next: string | null }[]>([]);
  const active = useRef<AbortController | null>(null);
  const [query, load] = useState<{ before?: string }>({});
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    let verified = false;
    const controller = new AbortController();
    active.current = controller;
    async function read() {
      setBusy(true);
      setError("");
      const user = await me();
      if (!current) return;
      const selected = user && await selectedFounder(user);
      if (!current) return;
      if (!selected?.siteId || selected.userId !== founder.userId || selected.siteId !== founder.siteId) {
        setPages([]);
        setError("로그인 계정이나 사이트가 바뀌었어요. 화면을 새로고침해 주세요.");
        return;
      }
      verified = true;
      const result = await fetchPage(selected.siteId.replace(/^founder-/, ""), query.before, controller.signal);
      if (current) setPages(previous => query.before ? [...previous, result] : [result]);
    }
    read().catch(reason => {
      if (!current) return;
      const code = statusOf(reason);
      if (verified && query.before && (code === undefined || (code >= 500 && code !== 501))) {
        setError(`이전 ${label}을 불러오지 못했어요. ‘이전 ${label} 더 보기’를 다시 눌러 주세요.`);
        return;
      }
      setPages([]);
      setError(code === 403 || code === 401 ? `이 사이트의 ${label} 내역을 볼 권한이 없어요.`
        : code === 501 ? `이 환경에서는 ${label} 내역을 볼 수 없어요.`
        : `${label} 내역을 불러오지 못했어요. 다시 확인해 주세요.`);
    }).finally(() => { if (current) setBusy(false); });
    const clear = () => {
      current = false;
      controller.abort();
      setPages([]);
      setError("");
      setBusy(false);
    };
    window.addEventListener("pagehide", clear);
    window.addEventListener("blur", clear);
    return () => {
      current = false;
      controller.abort();
      window.removeEventListener("pagehide", clear);
      window.removeEventListener("blur", clear);
    };
  }, [founder.siteId, founder.userId, query, fetchPage, label]);

  async function update(item: T) {
    const controller = active.current;
    if (!change || !controller || controller.signal.aborted || busy || !founder.siteId) return;
    setBusy(true);
    setError("");
    try {
      const result = await change(founder.siteId.replace(/^founder-/, ""), item, controller.signal);
      if (!controller.signal.aborted) {
        setPages(previous => previous.map(page => ({
          ...page, items: page.items.map(row => row === item ? result : row),
        })));
      }
    } catch (reason) {
      if (controller.signal.aborted) return;
      setPages([]);
      const code = statusOf(reason);
      setError(code === 401 || code === 403 ? "이 사이트의 기록을 변경할 권한이 없어요."
        : code === 409 ? "이미 시작된 예약이에요. 다시 확인해 주세요."
        : "변경 결과를 확인하지 못했어요. 다시 확인을 눌러 최신 상태를 확인해 주세요.");
    } finally {
      if (!controller.signal.aborted) {
        setBusy(false);
      }
    }
  }

  const next = pages.at(-1)?.next;
  return (
    <div aria-busy={busy}>
      <p>한국 시간 기준이에요.{label === "신청" && " 접수는 신청이 저장됐다는 뜻이에요. 연락 여부는 별도로 확인해 주세요."}</p>
      <button type="button" className="g-btn" disabled={busy}
        onClick={() => { setPages([]); load({}); }}>다시 확인</button>
      {error && <p role="alert">{error}</p>}
      {!busy && !error && !pages.length && <p>개인정보 보호를 위해 내용을 숨겼어요. 다시 확인을 눌러 주세요.</p>}
      {pages[0]?.items.length === 0 && <p>{label === "설문·리뷰" ? "아직 접수된 설문이나 리뷰가 없어요." : `아직 접수된 ${label}이 없어요.`}</p>}
      {pages.flatMap(page => page.items).map(item => render(item, busy, update))}
      {busy && <p role="status">{label} 내역을 확인하고 있어요.</p>}
      {next && <button type="button" className="g-btn" disabled={busy}
        onClick={() => load({ before: next })}>이전 {label} 더 보기</button>}
    </div>
  );
}

const moderation = { pending: "검토 대기", approved: "승인됨", hidden: "숨김" };
const refinement = { ready: "정제 완료", needs_review: "확인 필요", failed: "정제 실패" };

function voiceDetail(item: VoiceEntry) {
  const review = item.kind === "review";
  return (
    <details key={item.entryId}>
      <summary>
        <strong>{review ? "리뷰" : "설문"} · {moderation[item.moderation]}</strong>
        <time dateTime={item.receivedAt}>{received.format(new Date(item.receivedAt))}</time>
        <span>제출 번호 · {item.entryId}</span>
      </summary>
      <p>공개본 · {item.releaseId}</p>
      <dl>
        <dt>원문</dt>
        {review ? (
          <dd>
            <div>별점 {item.payload.rating}점</div>
            {item.payload.tags?.length ? <div>{item.payload.tags.join(" · ")}</div> : null}
            {item.payload.comment || "작성한 글이 없어요."}
          </dd>
        ) : (
          <dd>{item.surveyAnswers?.map(answer => (
            <div key={answer.id}><strong>{answer.label}</strong><br />{answer.value || "답변 없음"}</div>
          ))}</dd>
        )}
        <dt>정제 결과 · {refinement[item.refinement.status]}</dt>
        <dd>{item.refinement.redactedSummary || "표시할 요약이 없어요."}</dd>
      </dl>
    </details>
  );
}

function BookingDetail({ item, busy, update }: {
  item: BookingRecord;
  busy: boolean;
  update: (item: BookingRecord) => void;
}) {
  const pop = useRef<HTMLDialogElement>(null);
  const time = received.formatRange(new Date(item.startsAt), new Date(item.endsAt));
  const status = item.status === "confirmed" ? "예약 확정"
    : item.cancelledBy === "member" ? "예약자가 취소함" : "창업자가 취소함";
  return (
    <details>
      <summary>
        <strong>{status}</strong> {item.title}
        <span>{time}</span>
      </summary>
      <dl>
        <dt>예약자</dt><dd>{item.name} · {item.phone}</dd>
        <dt>접수 시각</dt><dd>{received.format(new Date(item.bookedAt))}</dd>
        <dt>예약 번호</dt><dd>{item.bookingId}</dd>
      </dl>
      {item.status === "confirmed" && Date.parse(item.startsAt) > Date.now() && (
        <button type="button" className="g-btn" disabled={busy} onClick={() => pop.current?.showModal()}>
          예약 취소
        </button>
      )}
      <Confirm pop={pop} title="예약을 취소할까요?" cancel="그대로 두기" action="예약 취소하기"
        busy={busy} onAction={() => { pop.current?.close(); update(item); }}>
        <p>{item.name}님 · {item.title} · {time}</p>
        <p>취소하면 되돌릴 수 없어요. 예약한 사람에게 직접 알려 주세요.</p>
      </Confirm>
    </details>
  );
}
