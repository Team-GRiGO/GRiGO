import { useEffect, useRef, useState } from "react";
import { detailOf, orderingSettings, saveOrdering, statusOf } from "./api";
import "./ordering.css";

type Settings = Awaited<ReturnType<typeof orderingSettings>>;
type Change = { path: string; body: object; key: string };

export function Ordering({ siteId }: { siteId: string }) {
  return <SiteOrdering key={siteId} siteId={siteId} />;
}

function SiteOrdering({ siteId }: { siteId: string }) {
  const [expanded, expand] = useState(false);
  return (
    <section className="g-ordering" aria-label="주문 설정과 재고">
      <button className="g-btn" type="button" aria-expanded={expanded} onClick={() => expand(!expanded)}>
        주문 설정과 재고 {expanded ? "닫기" : "보기"}
      </button>
      {expanded && <SettingsPanel site={siteId.replace(/^founder-/, "")} />}
    </section>
  );
}

function SettingsPanel({ site }: { site: string }) {
  const [data, setData] = useState<Settings>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState<Change>();
  const request = useRef<AbortController | null>(null);

  async function run(change?: Change) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError("");
    setRetry(undefined);
    let message = "";
    let saving = !!change;
    try {
      if (change) {
        try {
          await saveOrdering(site, change.path, change.body, change.key, controller.signal);
        } catch (reason) {
          if (controller.signal.aborted) return;
          const code = statusOf(reason);
          if (detailOf(reason) === "STOCK_CHANGED") {
            message = "재고가 바뀌었어요. 최신 수량을 확인한 뒤 다시 입력해 주세요.";
          } else if (detailOf(reason) === "LOGIN_CLOSED") {
            message = "주문을 받으려면 방문자 로그인을 먼저 켜 주세요.";
          } else if (detailOf(reason) === "Ordering is not ready on this server") {
            message = "이 서버에서는 아직 주문을 받을 수 없어요.";
          } else if (change.path !== "ordering" && (code === undefined || code >= 500)) {
            message = "재고 저장 결과를 확인하지 못했어요. 현재 수량을 확인한 뒤 필요하면 다시 입력해 주세요.";
          } else {
            throw reason;
          }
        }
      }
      saving = false;
      const result = await orderingSettings(site, controller.signal);
      if (!controller.signal.aborted) {
        setData(result);
        setError(message);
      }
    } catch (reason) {
      if (controller.signal.aborted) return;
      setData(undefined);
      const code = statusOf(reason);
      if (code === 401 || code === 403) {
        setError("이 사이트의 주문 설정을 볼 권한이 없어요.");
      } else if (code === 501) {
        setError("이 환경에서는 주문 설정을 사용할 수 없어요.");
      } else {
        setError(saving ? "저장 결과를 확인하지 못했어요. 다시 조회해 주세요." : "주문 설정을 불러오지 못했어요.");
        if (saving && change?.path === "ordering" && (code === undefined || code >= 500)) setRetry(change);
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  useEffect(() => {
    void run();
    return () => request.current?.abort();
  }, [site]);

  function save(path: string, body: object) {
    if (!busy) void run({ path, body, key: crypto.randomUUID() });
  }

  return (
    <div aria-busy={busy}>
      {error && <p role="alert">{error}</p>}
      {busy && <p role="status">주문 설정과 재고를 확인하고 있어요.</p>}
      <button type="button" className="g-btn" disabled={busy} onClick={() => void run()}>다시 조회</button>
      {retry && <button type="button" className="g-btn" disabled={busy} onClick={() => void run(retry)}>
        같은 요청 다시 보내기
      </button>}
      {data && <>
        <h2>주문 접수</h2>
        <p>{data.open ? "주문을 받고 있어요." : "주문 접수가 꺼져 있어요."}</p>
        <button type="button" className="g-btn" disabled={busy}
          onClick={() => save("ordering", { open: !data.open })}>
          {data.open ? "주문 접수 끄기" : "주문 접수 켜기"}
        </button>
        <h2>재고 관리</h2>
        <p>대기 중인 주문을 제외한 판매 가능 수량이에요. 취소되거나 만료되면 수량이 돌아와요.</p>
        {!data.items.length && <p>등록된 상품이 없어요.</p>}
        {data.items.map(item => (
          <form key={item.itemId + ":" + item.left} onSubmit={event => {
            event.preventDefault();
            const left = Number(new FormData(event.currentTarget).get("left"));
            save("ordering/stock/" + encodeURIComponent(item.itemId), { left, was: item.left });
          }}>
            <strong>{item.name}{item.visible ? "" : " · 숨김"}</strong>
            <span>{item.left === null ? "판매 전" : "남은 수량 " + item.left + "개"}</span>
            <label>
              판매 가능 수량
              <input type="number" name="left" min={0} max={1000000} step={1} required disabled={busy}
                aria-label={item.name + " 판매 가능 수량"} defaultValue={item.left ?? ""} />
            </label>
            <button type="submit" className="g-btn" disabled={busy}>재고 저장</button>
          </form>
        ))}
      </>}
    </div>
  );
}
