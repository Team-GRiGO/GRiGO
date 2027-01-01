import { useEffect, useState } from "react";
import { me, statusOf, submissions, type Founder, type InboxPage } from "./api";
import { selectedFounder } from "./workspaces";
import "./inbox.css";

const received = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", dateStyle: "medium", timeStyle: "medium",
});

export function Inbox({ founder }: { founder: Founder }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="g-inbox" aria-label="신청 내역">
      <button type="button" className="g-btn" aria-expanded={open}
        onClick={() => setOpen(!open)}>{open ? "신청 목록 닫기" : "신청 목록 보기"}</button>
      {open && <Entries founder={founder} />}
    </section>
  );
}

function Entries({ founder }: { founder: Founder }) {
  const [pages, setPages] = useState<InboxPage[]>([]);
  const [query, load] = useState<{ before?: string }>({});
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    let verified = false;
    const controller = new AbortController();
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
      const result = await submissions(selected.siteId.replace(/^founder-/, ""), query.before, controller.signal);
      if (current) setPages(previous => query.before ? [...previous, result] : [result]);
    }
    read().catch(reason => {
      if (!current) return;
      const code = statusOf(reason);
      if (verified && query.before && (code === undefined || (code >= 500 && code !== 501))) {
        setError("이전 신청을 불러오지 못했어요. ‘이전 신청 더 보기’를 다시 눌러 주세요.");
        return;
      }
      setPages([]);
      setError(code === 403 || code === 401 ? "이 사이트의 신청 내역을 볼 권한이 없어요."
        : code === 501 ? "이 환경에서는 신청 내역을 볼 수 없어요."
        : "신청 내역을 불러오지 못했어요. 다시 확인해 주세요.");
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
  }, [founder.siteId, founder.userId, query]);

  const next = pages.at(-1)?.next;
  return (
    <div aria-busy={busy}>
      <p>한국 시간 기준이에요. 접수는 신청이 저장됐다는 뜻이에요. 연락 여부는 별도로 확인해 주세요.</p>
      <button type="button" className="g-btn" disabled={busy}
        onClick={() => { setPages([]); load({}); }}>다시 확인</button>
      {error && <p role="alert">{error}</p>}
      {!busy && !error && !pages.length && <p>개인정보 보호를 위해 내용을 숨겼어요. 다시 확인을 눌러 주세요.</p>}
      {pages[0]?.items.length === 0 && <p>아직 접수된 신청이 없어요.</p>}
      {pages.flatMap(page => page.items).map(item => (
        <details key={item.submissionId}>
          <summary>
            <strong>접수됨</strong> <time dateTime={item.receivedAt}>{received.format(new Date(item.receivedAt))}</time>
            <span>접수 번호 · {item.submissionId}</span>
          </summary>
          <p>공개본 · {item.releaseId}</p>
          <dl>{item.answers.map(answer => (
            <div key={answer.id}><dt>{answer.label}</dt><dd>{answer.value || "답변 없음"}</dd></div>
          ))}</dl>
        </details>
      ))}
      {busy && <p role="status">신청 내역을 확인하고 있어요.</p>}
      {next && <button type="button" className="g-btn" disabled={busy}
        onClick={() => load({ before: next })}>이전 신청 더 보기</button>}
    </div>
  );
}
