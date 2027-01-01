"use client";
import React, { useEffect, useRef, useState } from "react";
import { offline } from "@grigo/renderer";
import { control } from "./api";
import styles from "./trial-hosting.module.css";

const features = { forms: "신청 받기", booking: "예약 받기" };
const states = { shared: "공용 사용 중", active: "전용 사용 중", paused: "공개 내림", reclaimed: "서버 회수" };
type Feature = keyof typeof features;
type Quote = {
  requestId: string;
  slug: string;
  host: string;
  feature: Feature;
  monthlyCost: number;
  currency: "KRW";
  validUntil: number;
};
type Status = {
  mode: "trial";
  state: keyof typeof states;
  version: number;
  now: number;
  host: string | null;
  feature: Feature | null;
  monthlyCost: number;
  currency: "KRW";
  serverId: string | null;
  dbAccess: boolean;
  dbRole: string | null;
  dataId: string;
  provisionCount: number;
  reclaimAt: number | null;
  quote: Quote | null;
};
type Route = Pick<Status, "host" | "feature" | "serverId">;
const money = (amount: number) => "월 " + amount.toLocaleString("ko-KR") + "원";
const shortId = (id: string) => id.replace(/^(?:server|sample)_([a-f0-9]{8})[a-f0-9]{24}$/, "$1");
const errors: Record<string, string> = {
  HOST_TAKEN: "다른 사이트가 이미 쓰는 시험 주소예요. 이름을 바꿔 주세요.",
  INVALID_HOST: "이 주소는 쓸 수 없어요. 영문, 숫자와 중간의 붙임표만 써서 다른 이름을 지어 주세요.",
  STATE_CHANGED: "다른 곳에서 상태를 바꿨어요. 최신 상태를 다시 확인해 주세요.",
  STATE_CONFLICT: "지금은 이 동작을 할 수 없어요. 최신 상태를 다시 확인해 주세요.",
  QUOTE_EXPIRED: "견적 시간이 지났어요. 비용을 다시 확인해 주세요.",
  QUOTE_CHANGED: "견적이 달라졌어요. 최신 비용을 다시 확인해 주세요.",
  APPROVAL_REQUIRED: "내 사이트의 주소와 시험 비용을 먼저 확인해 주세요.",
};
const local = (host: string) => ["127.0.0.1", "localhost", "[::1]"].includes(host);

export function TrialHosting({ siteId }: { siteId: string }) {
  if (process.env.NEXT_PUBLIC_TRIAL_HOSTING !== "1" ||
      process.env.NEXT_PUBLIC_FOUNDER_AUTH_MODE !== "mock" ||
      process.env.NEXT_PUBLIC_AUTH_MODE !== "mock" || offline ||
      typeof window === "undefined" || !local(window.location.hostname)) return null;
  if (!URL.canParse(control(), window.location.origin)) return null;
  const api = new URL(control(), window.location.origin);
  if (!local(api.hostname) || !["http:", "https:"].includes(api.protocol)) return null;
  const base = api.href.replace(/\/$/, "") + "/v1/sites/" + encodeURIComponent(siteId) + "/trial-hosting";
  return <HostingPanel key={base} base={base} />;
}

class HostingError extends Error {}

async function request<T>(url: string, signal: AbortSignal, body?: object, key?: string): Promise<T> {
  const response = await fetch(url, {
    method: body ? "POST" : "GET",
    credentials: "include", cache: "no-store", redirect: "error",
    signal: AbortSignal.any([signal, AbortSignal.timeout(10_000)]),
    headers: body ? { "Content-Type": "application/json", ...(key ? { "Idempotency-Key": key } : {}) } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if ([401, 403].includes(response.status)) throw new HostingError("ACCOUNT_REQUIRED");
  const result = await response.json();
  if (!response.ok) throw new HostingError(result.detail);
  return result;
}

function HostingPanel({ base }: { base: string }) {
  const [status, setStatus] = useState<Status>();
  const [slug, setSlug] = useState("");
  const [feature, setFeature] = useState<Feature>("forms");
  const [choosing, setChoosing] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [repeat, setRepeat] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const active = useRef<AbortController | null>(null);

  async function run(action: (signal: AbortSignal) => Promise<{ next?: Status; note?: string }>) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setNotice("");
    setError("");
    try {
      const { next, note } = await action(controller.signal);
      if (controller.signal.aborted) return;
      if (next) {
        if (next.mode !== "trial" || next.currency !== "KRW" ||
            (next.host && !next.host.endsWith(".hosting.test")) ||
            (next.quote && (next.quote.currency !== "KRW" || !next.quote.host.endsWith(".hosting.test"))))
          throw new Error();
        setStatus(next);
        setConfirmed(false);
        setRepeat(false);
        setChoosing(false);
        if (next.quote) {
          setSlug(next.quote.slug);
          setFeature(next.quote.feature);
        }
      }
      setNotice(note ?? "");
    } catch (cause) {
      if (controller.signal.aborted) return;
      const code = cause instanceof HostingError ? cause.message : "";
      if (code === "HOST_TAKEN" || code === "INVALID_HOST") {
        setChoosing(true);
        setConfirmed(false);
      } else if (code !== "APPROVAL_REQUIRED") {
        // A lost reply can mean the change already happened. Read before writing again.
        setStatus(undefined);
        setConfirmed(false);
      }
      setError(code === "ACCOUNT_REQUIRED" ? "사이트 소유 계정으로 다시 로그인해 주세요." :
        errors[code] ?? "연습 결과를 확인하지 못했어요. 상태를 다시 확인해 주세요.");
    } finally {
      if (active.current === controller) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  const change = (path = "", body?: object) =>
    run(async (signal) => ({ next: await request<Status>(base + path, signal, body) }));
  useEffect(() => {
    void change();
    return () => {
      active.current?.abort();
      active.current = null;
    };
  }, [base]);

  const quote = !choosing && status?.quote && status.now < status.quote.validUntil ? status.quote : null;
  function approve() {
    if (!confirmed || !quote || !status) return;
    const { requestId, slug, feature, monthlyCost } = quote;
    const body = { approved: true, ownerConfirmed: true, slug, feature, monthlyCost };
    const path = base + "/" + encodeURIComponent(requestId) + "/approve";
    return run(async (signal) => {
      const first = await request<Status>(path, signal, body, requestId);
      if (!repeat) return { next: first };
      for (let i = 0; i < 2; i++) {
        const again = await request<Status>(path, signal, body, requestId);
        if (again.state !== "active" || again.serverId !== first.serverId ||
            again.dbRole !== first.dbRole || again.provisionCount !== status.provisionCount + 1)
          throw new HostingError("STATE_CHANGED");
      }
      return { next: first, note: "같은 승인을 3번 보냈고 전용 환경은 1세트만 늘었어요." };
    });
  }

  function verifyRoute() {
    if (!status?.host) return;
    const path = base + "/route?host=" + encodeURIComponent(status.host);
    return run(async (signal) => {
      try {
        const result = await request<Route>(path, signal);
        if (status.state !== "active" || result.host !== status.host ||
            result.serverId !== status.serverId || result.feature !== status.feature)
          throw new HostingError("STATE_CHANGED");
        return { note: "시험 주소가 지금 쓰는 서버와 선택한 기능에 연결돼 있어요." };
      } catch (cause) {
        if (status.state !== "active" && cause instanceof HostingError && cause.message === "ROUTE_NOT_FOUND")
          return { note: "주소는 보관 중이고 방문자 연결은 꺼져 있어요." };
        throw cause;
      }
    });
  }

  const remaining = status?.reclaimAt ? Math.ceil((status.reclaimAt - status.now) / 86400) : 0;
  const version = status?.version;
  return (
    <section className={styles.section} aria-labelledby="hosting-title" aria-busy={busy}>
      <div className={styles.row}>
        <h2 id="hosting-title">전용 환경 연습</h2>
        {status && <span className={styles.badge}>{states[status.state]}</span>}
      </div>
      <p>가상 주소와 비용으로 연습해요. 실제 사이트는 바뀌지 않고 요금도 청구되지 않아요.</p>
      {status && <>
        <dl className={styles.summary}>
          <div><dt>현재 시험 비용</dt><dd>{money(status.monthlyCost)}</dd></div>
          {status.host && <div><dt>시험 주소</dt><dd>{status.host}</dd></div>}
          {status.feature && <div><dt>선택한 기능</dt><dd>{features[status.feature]}</dd></div>}
          <div><dt>누적 생성</dt><dd>{status.provisionCount}세트</dd></div>
          {status.serverId && <div><dt>서버 번호</dt><dd>{shortId(status.serverId)}</dd></div>}
          <div><dt>자료 번호</dt><dd>{shortId(status.dataId)}</dd></div>
          {status.host && <div><dt>자료 보관</dt><dd>{status.dbAccess ? "보존 · 접근 가능" : "보존 · 접근 중지"}</dd></div>}
        </dl>
        {status.state === "shared" && !quote && (
          <form className={styles.panel} onSubmit={(event) => {
            event.preventDefault();
            void change("/quotes", { version, slug: slug.trim().toLowerCase(), feature });
          }}>
            <p>신청이나 예약을 받으려면 이 사이트만 쓰는 서버와 자료 접근 권한이 필요해요.</p>
            <label className={styles.field}>사용할 기능
              <select value={feature} disabled={busy} onChange={(e) => setFeature(e.target.value as Feature)}>
                <option value="forms">신청 받기</option><option value="booking">예약 받기</option>
              </select>
            </label>
            <label className={styles.field}>시험 주소 이름
              <span className={styles.address}>
                <input value={slug} placeholder="my-site" autoComplete="off" spellCheck={false}
                  maxLength={63} disabled={busy} required onChange={(e) => setSlug(e.target.value)} />
                <span aria-hidden="true">.hosting.test</span>
              </span>
            </label>
            <small>영문과 숫자 사이에 붙임표를 쓸 수 있어요. 최대 63자예요.</small>
            <button className="g-btn g-btn--primary" disabled={busy || !slug.trim()}>시험 비용 확인</button>
          </form>
        )}
        {quote && (
          <div className={styles.panel}>
            <strong>{features[quote.feature]} · {money(quote.monthlyCost)}</strong>
            <p>{quote.host}</p>
            <small>승인하면 시험 서버와 자료 접근 권한을 준비해요. 견적은 연습 시간으로 10분간 유효해요.</small>
            <label className={styles.check}>
              <input type="checkbox" disabled={busy} checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
              내 사이트의 시험 주소와 월 비용을 확인했어요.
            </label>
            <label className={styles.check}>
              <input type="checkbox" disabled={busy} checked={repeat} onChange={(e) => setRepeat(e.target.checked)} />
              같은 승인 요청을 3번 보내 보기
            </label>
            <div className={styles.actions}>
              {status.state === "shared" && (
                <button type="button" className="g-btn" disabled={busy}
                  onClick={() => { setChoosing(true); setConfirmed(false); }}>다시 선택</button>
              )}
              <button type="button" className="g-btn g-btn--primary" disabled={busy || !confirmed} onClick={approve}>
                {status.state === "shared" ? "시험 승인하기" : "다시 승인하기"}
              </button>
            </div>
          </div>
        )}
        {status.state === "active" && (
          <p>공개를 내린 뒤 7일이 지나면 서버만 회수하고 주소와 자료는 보관해요. 유료 이용 만료와는 별개예요.</p>
        )}
        {status.state === "paused" && (
          <div className={styles.panel}>
            <strong>서버 회수까지 {remaining}일</strong>
            <p>지금 재개하면 같은 서버를 써요. 7일이 되면 자료 접근을 중지하고 서버를 회수해요.</p>
            <div className={styles.actions}>
              {remaining === 7 && <button type="button" className="g-btn" disabled={busy}
                onClick={() => change("/advance", { version, days: 6 })}>6일 경과</button>}
              <button type="button" className="g-btn" disabled={busy}
                onClick={() => change("/advance", { version, days: remaining })}>{remaining}일 경과</button>
            </div>
          </div>
        )}
        {status.state === "reclaimed" && !quote && (
          <p>7일이 지나 서버를 회수했어요. 같은 주소와 자료로 다시 시작하려면 비용 확인 후 새로 승인해 주세요.</p>
        )}
        {status.host && <div className={styles.actions}>
          <button type="button" className="g-btn" disabled={busy} onClick={verifyRoute}>시험 주소 연결 확인</button>
          {status.state === "active" ? (
            <button type="button" className="g-btn" disabled={busy}
              onClick={() => change("/unpublish", { version })}>연습 공개 내리기</button>
          ) : !quote && (
            <button type="button" className="g-btn g-btn--primary" disabled={busy}
              onClick={() => change("/resume", { version })}>
              {status.state === "paused" ? "공개 재개" : "재개 비용 확인"}
            </button>
          )}
        </div>}
      </>}
      {(busy || notice) && <p role="status">{busy ? "확인하고 있어요." : notice}</p>}
      {error && <p className={styles.error} role="alert">{error}</p>}
      {error && !status && <button type="button" className="g-btn" disabled={busy}
        onClick={() => change()}>상태 다시 확인</button>}
    </section>
  );
}
