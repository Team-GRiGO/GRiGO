"use client";

import { useEffect, useState } from "react";
import "./trial-checkout.css";

type Line = { sku: string; label: string; stock: number; unitPrice: number };
type Order = {
  orderId: string;
  label: string;
  quantity: number;
  amount: number;
  refunded: number;
  state: "UNKNOWN" | "PAID" | "FAILED" | "CANCELLED" | "PARTIAL";
};
type Catalog = {
  releaseId: string;
  items: Line[];
  connection: number;
  last?: Order;
  closed?: boolean;
};
const won = (v: number) => v.toLocaleString("ko-KR") + "원";
const status = {
  UNKNOWN: "결제를 확인하고 있어요. 다시 결제하지 마세요.",
  PAID: "시험 결제가 승인됐어요.",
  FAILED: "승인이 거절됐어요. 재고는 돌아왔어요.",
  CANCELLED: "전액 취소됐어요.",
  PARTIAL: "일부 금액이 환불됐어요.",
};

export function TrialCheckout({ api, site }: { api: string; site: string }) {
  const [catalog, set] = useState<Catalog>();
  const [sku, pick] = useState("kit");
  const [qty, amount] = useState(1);
  const [scenario, choose] = useState("approve");
  const [receipt, show] = useState<Order>();
  const [busy, lock] = useState(false);
  const [error, fail] = useState("");
  const [pending, uncertain] = useState<"" | "check" | "retry">("");
  const url = api + "/sites/" + encodeURIComponent(site) + "/trial-payments";
  const storage = "grigo-trial-payment-" + site;
  const product = catalog?.items.find((i) => i.sku === sku);

  useEffect(() => {
    if (new URLSearchParams(location.search).get("checkout") !== "trial")
      return;
    const controller = new AbortController();
    fetch(url, {
      credentials: "include",
      cache: "no-store",
      signal: controller.signal,
    })
      .then(async (r) => {
        if (!r.ok) throw Error();
        const c: Catalog = await r.json();
        if (controller.signal.aborted) return;
        set(c);
        const interrupted = sessionStorage.getItem(storage);
        show(interrupted ? undefined : c.last);
        uncertain(interrupted ? "retry" : "");
      })
      .catch(() => {
        if (!controller.signal.aborted)
          fail(
            "시험 상점을 열 수 없어요. 제작자가 사이트를 공개하고 시험 연결을 켰는지 확인해 주세요.",
          );
      });
    return () => controller.abort();
  }, [url, storage]);

  async function freshCatalog() {
    lock(true);
    try {
      const res = await fetch(url, {
        credentials: "include",
        cache: "no-store",
        signal: AbortSignal.timeout(12_000),
      });
      if (!res.ok) throw Error();
      const latest: Catalog = await res.json();
      set(latest);
      show(
        latest.closed || latest.last?.state === "UNKNOWN"
          ? latest.last
          : undefined,
      );
      if (latest.items.length && !latest.items.some((i) => i.sku === sku))
        pick(latest.items[0].sku);
      fail(
        latest.closed
          ? "새 주문을 받지 않아요. 이전 결제는 계속 확인할 수 있어요."
          : "",
      );
    } catch {
      fail("상품을 다시 불러오지 못했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      lock(false);
    }
  }

  async function send(read: boolean) {
    if (busy || !catalog) return;
    lock(true);
    fail("");
    try {
      const saved = sessionStorage.getItem(storage);
      const request = saved
        ? JSON.parse(saved)
        : read
          ? {}
          : product
            ? {
                key: crypto.randomUUID(),
                body: {
                  sku,
                  quantity: qty,
                  expectedAmount: product.unitPrice * qty,
                  currency: "KRW",
                  connection: catalog.connection,
                  releaseId: catalog.releaseId,
                  simulate: scenario,
                },
              }
            : null;
      if (!request) return;
      if (!read) {
        sessionStorage.setItem(storage, JSON.stringify(request));
        uncertain("retry");
      }
      const lookup =
        read && !saved && receipt ? { orderId: receipt.orderId } : undefined;
      const result = await fetch(url + (read ? "/reconcile" : "/orders"), {
        method: "POST",
        credentials: "include",
        headers: read
          ? saved
            ? { "Idempotency-Key": request.key }
            : lookup
              ? { "Content-Type": "application/json" }
              : {}
          : {
              "Content-Type": "application/json",
              "Idempotency-Key": request.key,
            },
        body: JSON.stringify(read ? lookup : request.body),
        signal: AbortSignal.timeout(12_000),
      });
      if (!result.ok) {
        if (result.status >= 500) throw Error();
        const message = (await result.json()).detail;
        if (result.status === 409 && message === "RECONCILE_FIRST") {
          // The server refused this new order. Recheck the earlier receipt.
          sessionStorage.removeItem(storage);
          uncertain("check");
          fail("이전 결제의 결과 확인이 필요해요.");
          return;
        }
        if (message === "VISITOR_CHANGED" || message === "VISIT_REQUIRED") {
          uncertain("check");
          fail(
            "방문 세션이 바뀌었어요. 중복 주문을 막기 위해 재주문을 중지했어요. 제작자에게 원거래 확인을 요청하세요.",
          );
          return;
        }
        if (read && saved && result.status === 404) {
          fail(
            "서버가 이 주문을 아직 받지 못했어요. 같은 요청으로 재시도해 주세요.",
          );
          return;
        }
        if (!read) {
          sessionStorage.removeItem(storage);
          uncertain("");
        }
        if (!read && message === "QUOTE_CHANGED") {
          await freshCatalog();
          fail("주문 조건이 바뀌었어요. 새 금액을 확인한 뒤 다시 선택하세요.");
          return;
        }
        fail(
          message === "NOT_ENOUGH_STOCK"
            ? "남은 수량이 부족해요."
            : "주문을 확인하지 못했어요. 새로고침 후 다시 확인해 주세요.",
        );
        return;
      }
      show(await result.json());
      sessionStorage.removeItem(storage);
      uncertain("");
    } catch {
      fail(
        "응답을 받지 못했어요. 결제 확인 또는 같은 요청으로 다시 시도해 주세요.",
      );
    } finally {
      lock(false);
    }
  }

  if (!catalog && !error) return null;
  return (
    <section className="g-trial-checkout" aria-labelledby="trial-title">
      <div className="g-trial-heading">
        <span>테스트</span>
        <h2 id="trial-title">주문 · 결제</h2>
      </div>
      <p>가상 주문으로 연습해요. 실제 청구는 없습니다.</p>
      {catalog?.closed && <p>현재는 이전 결제 결과만 확인할 수 있어요.</p>}
      {error && <p role="alert">{error}</p>}
      {receipt && (
        <div className="g-trial-receipt" role="status">
          <strong>{status[receipt.state]}</strong>
          <p>
            {receipt.label} × {receipt.quantity} · {won(receipt.amount)}
          </p>
          {receipt.refunded > 0 && (
            <p>
              환불 {won(receipt.refunded)} · 잔액{" "}
              {won(receipt.amount - receipt.refunded)}
            </p>
          )}
          <small>주문번호 {receipt.orderId}</small>
        </div>
      )}
      {product && !pending && !receipt && (
        <>
          <label>
            시험 상품
            <select value={sku} onChange={(e) => pick(e.target.value)}>
              {catalog?.items.map((p) => (
                <option key={p.sku} value={p.sku}>
                  {p.label} · {won(p.unitPrice)}
                </option>
              ))}
            </select>
          </label>
          <label>
            수량
            <select
              value={qty}
              onChange={(e) => amount(Number(e.target.value))}
            >
              {[1, 2, 3, 4, 5].map((n) => (
                <option key={n} value={n}>
                  {n}개
                </option>
              ))}
            </select>
          </label>
          <label>
            시험 상황
            <select value={scenario} onChange={(e) => choose(e.target.value)}>
              <option value="approve">승인</option>
              <option value="timeout">승인 후 응답 유실</option>
              <option value="decline">거절</option>
            </select>
          </label>
          <button disabled={busy} onClick={() => send(false)}>
            {won(qty * product.unitPrice)} 시험 결제
          </button>
        </>
      )}
      {(pending || receipt) && (
        <div className="g-trial-buttons">
          <button disabled={busy} onClick={() => send(true)}>
            결제 결과 확인
          </button>
          {pending === "retry" ? (
            <button disabled={busy} onClick={() => send(false)}>
              같은 요청 재시도
            </button>
          ) : (
            receipt &&
            !catalog?.closed &&
            receipt.state !== "UNKNOWN" && (
              <button disabled={busy} onClick={freshCatalog}>
                새 주문
              </button>
            )
          )}
        </div>
      )}
    </section>
  );
}
