"use client";

import { useEffect, useRef, useState } from "react";
import { addressOf, control } from "./api";
import "./trial-payments.css";

type Merchant = "test-1" | "test-2";
type Order = {
  orderId: string;
  merchant: Merchant;
  amount: number;
  refunded: number;
  label: string;
  quantity: number;
  state: "PAID" | "UNKNOWN" | "FAILED" | "PARTIAL" | "CANCELLED";
};
type Dashboard = {
  connection: { enabled: boolean; merchant: Merchant };
  orders: Order[];
  nextCursor: string | null;
};
type View = { unknownOnly: boolean; cursors: string[]; orderId?: string };
const firstPage: View = { unknownOnly: false, cursors: [] };

function query({ unknownOnly, cursors, orderId }: View) {
  if (orderId) return "?orderId=" + encodeURIComponent(orderId);
  const params = new URLSearchParams({ limit: "10" });
  const before = cursors.at(-1);
  if (before) params.set("before", before);
  if (unknownOnly) params.set("unknownOnly", "true");
  return "?" + params.toString();
}

const state = {
  PAID: "승인 완료",
  UNKNOWN: "확인 필요",
  FAILED: "승인 거절",
  PARTIAL: "부분 환불",
  CANCELLED: "전액 취소",
};
const won = (n: number) => n.toLocaleString("ko-KR") + "원";

async function call(path: string, body?: object, key?: string) {
  const response = await fetch(control() + path, {
    method: body ? "POST" : "GET",
    credentials: "include",
    cache: "no-store",
    signal: AbortSignal.timeout(12_000),
    body: body && JSON.stringify(body),
    headers: body
      ? {
          "Content-Type": "application/json",
          ...(key ? { "Idempotency-Key": key } : {}),
        }
      : {},
  });
  if (!response.ok) throw Error(String(response.status));
  return response.json();
}

export function TrialPayments({ site }: { site: string }) {
  const [data, update] = useState<Dashboard>();
  const [message, tell] = useState("");
  const [busy, wait] = useState(false);
  const [open, expand] = useState(false);
  const [view, show] = useState<View>(firstPage);
  const [mark, refresh] = useState(0);
  const base = "/v1/sites/" + encodeURIComponent(site) + "/trial-payments";
  const running = useRef(false);
  useEffect(() => {
    if (!open) return;
    let current = true;
    wait(true);
    call(base + query(view))
      .then((result) => {
        if (current) update(result);
      })
      .catch(() => {
        if (current) {
          update(undefined);
          tell(
            "거래를 불러오지 못했어요. 계정과 연결을 확인하고 다시 불러오세요.",
          );
        }
      })
      .finally(() => {
        if (current) wait(false);
      });
    return () => {
      current = false;
    };
  }, [base, open, mark, view]);

  function navigate(next: View) {
    if (busy || running.current) return;
    wait(true);
    tell("");
    update(undefined);
    show(next);
    refresh((n) => n + 1);
  }

  async function change(
    path: string,
    body: object,
    key?: string,
    orderId?: string,
  ) {
    if (running.current || busy) return;
    wait(true);
    running.current = true;
    tell("");
    try {
      const reply = await call(base + path, body, key);
      tell(
        reply.state === "UNKNOWN"
          ? "결과가 확정되지 않았어요. 원거래를 조회하세요."
          : "시험 내역에 반영했어요.",
      );
    } catch (err) {
      tell(
        err instanceof Error && err.message === "409"
          ? "거래 상태 또는 환불 금액을 확인해 주세요."
          : "요청 결과를 확인하지 못했어요. 원거래를 먼저 확인해 주세요.",
      );
    } finally {
      running.current = false;
      // A confirmed order leaves the pending list. Keep its original merchant
      // and refund actions in view even if the write response was lost.
      if (orderId) {
        show({ ...view, orderId });
        update(undefined);
      }
      refresh((n) => n + 1);
    }
  }
  const config = data?.connection;
  const configure = (merchant: Merchant, enabled: boolean) =>
    change("/connection", { merchant, enabled, mode: "test" });
  const visitor = addressOf(site.replace(/^founder-/, "")) + "&checkout=trial";
  return (
    <section className="g-test-pay" aria-label="시험 결제">
      <button
        type="button"
        className="g-test-summary"
        aria-expanded={open}
        disabled={busy}
        onClick={() => {
          expand(!open);
          tell("");
          update(undefined);
          show(firstPage);
        }}
      >
        <span>시험 결제</span>
        <span>{open ? "닫기" : "거래 확인"}</span>
      </button>
      {open && (
        <div className="g-test-body" aria-busy={busy}>
          <p>가상 주문과 시험 가맹점으로만 처리해요. 매출에 포함되지 않아요.</p>
          {message && <p role="status">{message}</p>}
          {config && (
            <>
              <div className="g-test-line">
                <label>
                  시험 가맹점{" "}
                  <select
                    disabled={busy}
                    value={config.merchant}
                    onChange={(e) =>
                      configure(e.target.value as Merchant, config.enabled)
                    }
                  >
                    <option value="test-1">가맹점 1</option>
                    <option value="test-2">가맹점 2</option>
                  </select>
                </label>
                <button
                  type="button"
                  className={config.enabled ? "g-btn" : "g-btn g-btn--primary"}
                  disabled={busy}
                  onClick={() => configure(config.merchant, !config.enabled)}
                >
                  {config.enabled ? "연결 해제" : "시험 연결"}
                </button>
              </div>
              {config.enabled && (
                <p>
                  공개 후{" "}
                  <a href={visitor} rel="noopener noreferrer" target="_blank">
                    방문자 시험 주문 열기 ↗
                  </a>
                </p>
              )}
            </>
          )}
          <div className="g-test-line">
            <strong>
              {view.orderId ? "시험 거래 상세" : "시험 거래 내역"}
            </strong>
            <button
              className="g-btn"
              type="button"
              disabled={busy}
              onClick={() => navigate(view)}
            >
              {!data
                ? "다시 불러오기"
                : view.orderId
                  ? "상세 새로고침"
                  : "목록 새로고침"}
            </button>
          </div>
          {view.orderId ? (
            <button
              className="g-btn"
              type="button"
              disabled={busy}
              onClick={() => navigate({ ...view, orderId: undefined })}
            >
              거래 목록으로
            </button>
          ) : (
            <div className="g-test-line g-test-nav">
              <button
                className="g-btn"
                type="button"
                aria-pressed={view.unknownOnly}
                disabled={busy}
                onClick={() =>
                  navigate({ unknownOnly: !view.unknownOnly, cursors: [] })
                }
              >
                확인 필요만 보기
              </button>
              {(view.cursors.length > 0 || data?.nextCursor) && (
                <nav aria-label="시험 거래 내역">
                  <button
                    type="button"
                    className="g-btn"
                    disabled={busy || !view.cursors.length}
                    onClick={() =>
                      navigate({ ...view, cursors: view.cursors.slice(0, -1) })
                    }
                  >
                    이전 목록
                  </button>
                  <span>{view.cursors.length + 1}쪽</span>
                  <button
                    type="button"
                    className="g-btn"
                    disabled={busy || !data?.nextCursor}
                    onClick={() => {
                      if (data?.nextCursor)
                        navigate({
                          ...view,
                          cursors: [...view.cursors, data.nextCursor],
                        });
                    }}
                  >
                    다음 목록
                  </button>
                </nav>
              )}
            </div>
          )}
          {busy && !data && <p role="status">거래를 불러오고 있어요.</p>}
          {data?.orders.length === 0 && (
            <p>
              {view.cursors.length
                ? "이 목록에 남은 거래가 없어요. 이전 목록을 확인해 주세요."
                : view.unknownOnly
                  ? "확인이 필요한 거래가 없어요."
                  : "아직 시험 주문이 없어요."}
            </p>
          )}
          {data?.orders.map((item) => (
            <Transaction
              key={item.orderId + "/" + item.state + "/" + item.refunded}
              item={item}
              busy={busy}
              change={(path, body, key) =>
                change(path, body, key, item.orderId)
              }
            />
          ))}
        </div>
      )}
    </section>
  );
}

function Transaction({
  item,
  busy,
  change,
}: {
  item: Order;
  busy: boolean;
  change: (path: string, body: object, key?: string) => Promise<void>;
}) {
  const balance = item.amount - item.refunded;
  const [value, set] = useState(String(balance));
  const [lost, drop] = useState(false);
  const refundable = item.state === "PAID" || item.state === "PARTIAL";
  const valid = /^[1-9]\d*$/.test(value) && Number(value) <= balance;
  const path = "/" + encodeURIComponent(item.orderId);
  return (
    <article className="g-test-order">
      <strong>
        {state[item.state]} · {item.label} × {item.quantity}
      </strong>
      <small>
        주문번호 {item.orderId} · 가맹점 {item.merchant.slice(-1)}
      </small>
      {item.state === "UNKNOWN" && (
        <p>승인이나 환불을 다시 요청하지 말고 원거래를 조회하세요.</p>
      )}
      <p>
        주문 {won(item.amount)} · 환불 {won(item.refunded)} · 잔액{" "}
        {won(item.state === "FAILED" ? 0 : balance)}
      </p>
      {refundable && (
        <>
          <label>
            환불액{" "}
            <input
              value={value}
              disabled={busy}
              inputMode="numeric"
              onChange={(e) => set(e.target.value)}
            />{" "}
            원
          </label>
          <label>
            <input
              type="checkbox"
              checked={lost}
              disabled={busy}
              onChange={(e) => drop(e.target.checked)}
            />{" "}
            환불 응답 유실 시험
          </label>
          {!valid && (
            <p role="alert">환불액은 1원부터 {won(balance)}까지 입력하세요.</p>
          )}
        </>
      )}
      <div className="g-test-line">
        <button
          type="button"
          className="g-btn"
          disabled={busy}
          onClick={() => change(path + "/reconcile", {})}
        >
          원거래 조회
        </button>
        {refundable && (
          <button
            type="button"
            className="g-btn"
            disabled={busy || !valid}
            onClick={() =>
              change(
                path + "/refund",
                {
                  amount: Number(value),
                  expectedRefunded: item.refunded,
                  lostResponse: lost,
                },
                [item.orderId, item.refunded, value, Number(lost)].join("-"),
              )
            }
          >
            {Number(value) === balance ? "전액 취소" : "부분 환불"}
          </button>
        )}
      </div>
    </article>
  );
}
