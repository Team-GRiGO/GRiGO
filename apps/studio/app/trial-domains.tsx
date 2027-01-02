"use client";
import React, { useEffect, useRef, useState } from "react";
import { control } from "./api";
import styles from "./trial-domains.module.css";

const labels = {
  quoted: "견적 확인",
  quoteExpired: "견적 만료",
  checking: "등록 결과 확인 필요",
  review: "등록 정보 불일치",
  registered: "시험 등록 완료",
  expired: "시험 등록 기간 종료",
};

type Entry = {
  requestId: string;
  domain: string;
  provider: "google" | "kakao";
  siteId: string;
  years: number;
  amount: number;
  renewal: number;
  validUntil: number;
  expiresAt: number | null;
  status: keyof typeof labels;
};

const money = (value: number) => value.toLocaleString("ko-KR") + "원";
const when = (value: number) => new Date(value * 1000).toLocaleString("ko-KR");
const errors: Record<string, string> = {
  DOMAIN_TAKEN: "이미 신청된 주소예요. 다른 이름을 입력해 주세요.",
  QUOTE_EXPIRED: "견적이 만료됐어요. 비용을 다시 확인해 주세요.",
  QUOTE_CHANGED: "견적과 신청 내용이 달라요. 비용을 다시 확인해 주세요.",
};

class RequestError extends Error {
  constructor(readonly code: number, detail: string) {
    super(errors[detail] ?? (code === 401 || code === 403
      ? "사이트 소유 계정으로 다시 로그인해 주세요."
      : "시험 등록 정보를 확인하지 못했어요. 잠시 후 다시 확인해 주세요."));
  }
}

async function send<T>(path: string, init: RequestInit = {}): Promise<T> {
  const endpoint = new URL(control() + path, window.location.origin);
  const local = ["127.0.0.1", "localhost", "[::1]"];
  if (!local.includes(window.location.hostname) || !local.includes(endpoint.hostname))
    throw new RequestError(404, "");
  const response = await fetch(endpoint.href, {
    credentials: "include",
    cache: "no-store",
    ...init,
    signal: init.signal ? AbortSignal.any([init.signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000),
  });
  const data = await response.json();
  if (!response.ok) throw new RequestError(response.status, data.detail);
  return data;
}

const pending = (row: Entry) => row.status === "checking" || row.status === "review";
const submitted = (row: Entry) => row.status !== "quoted" && row.status !== "quoteExpired";

export function TrialDomains({ siteId }: { siteId: string }) {
  const path = "/v1/sites/" + encodeURIComponent(siteId) + "/trial-domains";
  const [rows, setRows] = useState<Entry[] | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [domain, setDomain] = useState("");
  const [years, setYears] = useState(1);
  const [quote, setQuote] = useState<Entry | null>(null);
  const [owner, setOwner] = useState(false);
  const [approved, setApproved] = useState(false);
  const [lost, setLost] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    send<Entry[]>(path, { signal: controller.signal }).then((items) => {
      if (!controller.signal.aborted) setRows(items.filter(submitted));
    }).catch(() => {
      if (!controller.signal.aborted) setError("시험 신청 내역을 불러오지 못했어요.");
    });
    return () => controller.abort();
  }, [path, refresh]);

  function select(current: Entry | null) {
    if (current) {
      setDomain(current.domain);
      setYears(current.years);
    }
    setOwner(false);
    setApproved(false);
    setLost(false);
    setQuote(current);
  }

  async function submit(action: "quote" | "register" | "check", entry?: Entry) {
    if (lock.current || rows === null) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      if (action === "quote") {
        select(await send<Entry>(path + "/quotes", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ domain: domain.trim().toLowerCase(), years }),
        }));
        return;
      }
      if (!entry) return;
      const { requestId, domain: name, years: term, amount, renewal } = entry;
      const result = await send<Entry>(path + "/" + requestId + "/" + action, {
        method: "POST",
        ...(action === "register" ? {
          headers: { "Content-Type": "application/json", "Idempotency-Key": requestId },
          body: JSON.stringify({
            domain: name, years: term, amount, renewal, ownerConfirmed: owner, approved, loseResponse: lost,
          }),
        } : {}),
      });
      const rest = rows.filter((item) => item.requestId !== requestId);
      if (submitted(result)) {
        setRows([result, ...rest]);
        if (action === "register") {
          select(null);
          setDomain("");
        }
      } else {
        setRows(rest);
        select(result.status === "quoted" ? result : null);
        setError(result.status === "quoted"
          ? "접수 기록이 없어요. 명의와 견적을 다시 확인해 주세요."
          : errors.QUOTE_EXPIRED);
      }
    } catch (reason) {
      if (action === "register" && entry && (!(reason instanceof RequestError) || reason.code >= 500)) {
        // A timeout can hide a successful order. Only offer lookup by the original ID.
        setRows([{ ...entry, status: "checking" }, ...rows.filter((item) => item.requestId !== entry.requestId)]);
        select(null);
        setDomain("");
        setError("신청 응답을 받지 못했어요. 아래에서 기존 신청 결과를 다시 확인해 주세요.");
      } else {
        if (action === "register") select(null);
        setError(reason instanceof RequestError ? reason.message : "연결이 끊겼어요. 다시 확인해 주세요.");
      }
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  return (
    <section className={styles.section} aria-labelledby="trial-domain-title">
      <header>
        <h2 id="trial-domain-title">별도 도메인 등록</h2>
        <span>시험 전용</span>
      </header>
      <p>실제 구매나 결제는 없고, 공개 주소도 바뀌지 않아요.</p>
      <div className={styles.monthly}>
        <strong>월 이용 주소 · 이름.grigo.site</strong>
        <span>플랫폼 제공 · 등록비 없음 · 월 요금 미확정</span>
      </div>
      {rows === null ? (
        error ? <button type="button" onClick={() => setRefresh(refresh + 1)}>내역 다시 불러오기</button>
          : <p role="status">신청 내역을 불러오고 있어요.</p>
      ) : quote ? (
        <div className={styles.review}>
          <strong>{quote.domain} · {quote.years}년</strong>
          <small>대상 사이트 {quote.siteId}</small>
          <p>시험 등록 원가 {money(quote.amount)} · 갱신 시 연 {money(quote.renewal)}</p>
          <small>견적 유효 기한 {when(quote.validUntil)}</small>
          <label>
            <input type="checkbox" disabled={busy} checked={owner} onChange={(e) => setOwner(e.target.checked)} />
            {quote.provider === "google" ? "Google" : "카카오"} 시험 계정 명의를 확인했어요.
          </label>
          <label>
            <input type="checkbox" disabled={busy} checked={approved} onChange={(e) => setApproved(e.target.checked)} />
            기간과 금액을 확인하고 시험 등록에 동의해요.
          </label>
          <label>
            <input type="checkbox" disabled={busy} checked={lost} onChange={(e) => setLost(e.target.checked)} />
            신청 응답이 끊기는 상황도 시험하기
          </label>
          <div className={styles.actions}>
            <button type="button" disabled={busy} onClick={() => select(null)}>견적 변경</button>
            <button type="button" className={styles.primary} disabled={busy || !owner || !approved}
              onClick={() => submit("register", quote)}>시험 등록 신청</button>
          </div>
        </div>
      ) : (
        <form className={styles.form} onSubmit={(e) => { e.preventDefault(); void submit("quote"); }}>
          <label>시험 도메인
            <input required placeholder="atelier.test" autoCapitalize="none" spellCheck={false}
              pattern="[A-Za-z0-9](?:[A-Za-z0-9\x2D]{0,61}[A-Za-z0-9])?[.][tT][eE][sS][tT]"
              title="영문, 숫자, 하이픈으로 만든 이름 뒤에 .test를 붙여 주세요."
              value={domain} onChange={(e) => setDomain(e.target.value)} disabled={busy} />
          </label>
          <label>등록 기간
            <select disabled={busy} value={years} onChange={(e) => setYears(Number(e.target.value))}>
              {[1, 2, 3].map((n) => <option key={n} value={n}>{n}년</option>)}
            </select>
          </label>
          <button className={styles.primary} disabled={busy || !domain.trim()}>비용 확인</button>
          <small>영문, 숫자, 하이픈으로 만든 이름에 .test를 붙여 주세요.</small>
        </form>
      )}
      {error && <p role="alert" className={styles.error}>{error}</p>}
      {busy && <p role="status">등록 정보를 확인하고 있어요.</p>}
      <div aria-live="polite">
        {rows?.length === 0 && <small>아직 신청한 시험 도메인이 없어요.</small>}
        {rows?.map((row) => (
          <article className={styles.item} key={row.requestId}>
            <strong>{row.domain} · {labels[row.status]}</strong>
            <small>{row.years}년 · {money(row.amount)} · 신청 번호 {row.requestId.slice(0, 8)}</small>
            {row.status === "registered" && row.expiresAt && <small>종료 예정 {when(row.expiresAt)}</small>}
            {row.status === "review" && <p>등록 기록과 신청 정보가 달라요. 재신청 없이 결과를 확인해 주세요.</p>}
            {pending(row) && <button type="button" disabled={busy} onClick={() => submit("check", row)}>
              등록 결과 다시 확인
            </button>}
          </article>
        ))}
      </div>
    </section>
  );
}
