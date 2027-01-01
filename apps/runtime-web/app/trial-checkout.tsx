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

// Use the site's button colour, even for pale brands on a white checkout.
function checkoutTheme(color?: string) {
  if (!color || !/^#[\da-f]{6}$/i.test(color)) return;
  const [r, g, b] = [1, 3, 5].map((i) => {
    const v = parseInt(color.slice(i, i + 2), 16) / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return {
    "--apply": color,
    "--on-apply": luminance > 0.179 ? "#000" : "#fff",
  } as React.CSSProperties;
}

export function TrialCheckout({
  api,
  site,
  color,
}: {
  api: string;
  site: string;
  color?: string;
}) {
  const [catalog, set] = useState<Catalog>();
  const [sku, pick] = useState("kit");
  const [qty, amount] = useState(1);
  const [scenario, choose] = useState("approve");
  const [receipt, show] = useState<Order>();
  const [busy, lock] = useState(false);
  const [error, fail] = useState("");
  const [pending, uncertain] = useState<"" | "check" | "retry" | "verify">("");
  const [confirmed, confirm] = useState(false);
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
        uncertain(
          !interrupted
            ? ""
            : JSON.parse(interrupted).needsReview
              ? "verify"
              : "retry",
        );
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
    if (busy || !catalog || (!read && pending && pending !== "retry")) return;
    lock(true);
    fail("");
    try {
      const saved = sessionStorage.getItem(storage);
      if ((pending === "verify" || pending === "retry") && !saved) {
        uncertain("verify");
        fail("이전 방문에서만 결제 결과를 확인할 수 있어요.");
        return;
      }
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
        if (
          message === "VISITOR_CHANGED" ||
          message === "VISIT_REQUIRED" ||
          (read && result.status === 404 && (pending === "verify" || receipt))
        ) {
          // A new visit cannot prove what happened to the original order.
          // Keep its key for lookups, never for another purchase.
          uncertain("verify");
          confirm(false);
          show(undefined);
          if (saved && !request.needsReview) {
            sessionStorage.setItem(
              storage,
              JSON.stringify({ ...request, needsReview: true }),
            );
          }
          return;
        }
        if (read && saved && result.status === 404) {
          fail(
            "이 방문에서 주문을 찾지 못했어요. 같은 요청으로 재시도해 주세요.",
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
        !read || pending === "retry"
          ? "응답을 받지 못했어요. 결제 결과를 확인하거나 같은 요청으로 재시도해 주세요."
          : "응답을 받지 못했어요. 잠시 후 결제 결과를 다시 확인해 주세요.",
      );
    } finally {
      lock(false);
    }
  }

  async function forgetAfterReview() {
    if (busy || pending !== "verify" || !confirmed) return;
    sessionStorage.removeItem(storage);
    uncertain("");
    confirm(false);
    set(undefined);
    await freshCatalog();
  }

  if (!catalog && !error) return null;
  return (
    <section
      className="g-trial-checkout"
      aria-labelledby="trial-title"
      style={checkoutTheme(color)}
    >
      <div className="g-trial-heading">
        <span>테스트</span>
        <h2 id="trial-title">주문 · 결제</h2>
      </div>
      <p>가상 주문으로 연습해요. 실제 청구는 없습니다.</p>
      {catalog?.closed && <p>현재는 이전 결제 결과만 확인할 수 있어요.</p>}
      {error && <p role="alert">{error}</p>}
      {pending === "verify" && (
        <>
          <p role="alert">
            방문 정보가 바뀌어 주문을 멈췄어요. 제작자에게 원거래 확인을
            요청하세요.
          </p>
          <label className="g-trial-confirm">
            <input
              type="checkbox"
              checked={confirmed}
              disabled={busy}
              onChange={(e) => confirm(e.target.checked)}
            />
            제작자와 이전 주문 결과를 확인했어요
          </label>
          <p>이 탭의 요청만 지워요. 주문을 취소하거나 새 결제를 하지 않아요.</p>
        </>
      )}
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
      {product && !catalog?.closed && !pending && !receipt && (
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
          {pending === "verify" ? (
            <button disabled={busy || !confirmed} onClick={forgetAfterReview}>
              이 탭의 요청 지우기
            </button>
          ) : pending === "retry" ? (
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
