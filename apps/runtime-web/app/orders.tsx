import { CSSProperties, useEffect, useRef, useState } from "react";
import { Apply, moment } from "@grigo/renderer";
import { FIELDS } from "./booking";
import { catalogHref, type Item, Photo, won } from "./catalog";
import styles from "./catalog.module.css";

type Kept = { itemId: string; quantity: number };
type Order = {
  orderId: string;
  orderedAt: string;
  expiresAt: string;
  status: "waiting" | "cancelled" | "expired";
  items: (Kept & { name: string; price: number })[];
  total: number;
  name: string;
  phone: string;
};
type Screen = { api: string; site: string; style: CSSProperties; onLogin: () => void };
// 서버의 packages/orders.py와 같은 한도다.
const KINDS = 20, EACH = 99;
// 기기의 시계는 틀릴 수 있어 서버가 알려준 상태만 본다.
const waiting = (order: Order) => order.status === "waiting";

// 장바구니에는 번호와 수량만 둔다. 이름과 가격은 볼 때마다 서버에서 읽는다.
const cartOf = (site: string) => "grigo-cart-" + site;
export function readCart(site: string): Kept[] {
  try {
    const kept: unknown = JSON.parse(localStorage.getItem(cartOf(site)) ?? "[]");
    return Array.isArray(kept)
      ? kept.filter((k) => /^item_[0-9a-f]{32}$/.test(k?.itemId) && Number.isInteger(k.quantity)
        && k.quantity >= 1 && k.quantity <= EACH).slice(0, KINDS)
      : [];
  } catch {
    return [];
  }
}
function keepCart(site: string, kept: Kept[]) {
  try {
    localStorage.setItem(cartOf(site), JSON.stringify(kept));
    return true;
  } catch {
    return false;
  }
}

// 로그인하면 홈으로 돌아온다. 떠나기 전에 보던 상품 화면을 적어 두고 한 번만 돌려보낸다.
const BACK = "grigo-shop-back";
export function keepPlace() {
  try {
    sessionStorage.setItem(BACK, location.search);
    // 로그인하지 않고 뒤로 가기로 돌아와 화면이 그대로 되살아나면 지운다.
    addEventListener("pageshow", () => sessionStorage.removeItem(BACK), { once: true });
  } catch {
    // 저장할 수 없는 브라우저에서는 방문자가 상품 화면을 다시 연다.
  }
}
export function placeToReturn(site: string) {
  let kept: string | null = null;
  try {
    kept = sessionStorage.getItem(BACK);
    sessionStorage.removeItem(BACK);
  } catch {
    return "";
  }
  const here = new URLSearchParams(location.search), there = new URLSearchParams(kept ?? "");
  // 로그인하지 못하고 돌아왔으면 그 안내를 보여준다.
  if (here.has("products") || here.has("denied") || here.has("loginError")) return "";
  return there.get("site") === site && there.has("products") ? "/?" + there : "";
}

// 주문을 받는지와 상품마다 남은 수량. 로그인을 받지 않는 사이트는 주문도 받지 않는다.
export type Ordering = { state: "checking" | "failed" | "closed" | "open"; left: Record<string, number> };
async function readOrdering(api: string, site: string): Promise<Ordering> {
  const res = await fetch(`${api}/sites/${encodeURIComponent(site)}/ordering`, { cache: "no-store" });
  if (!res.ok) throw Error();
  const { open, items }: { open: boolean; items: { itemId: string; left: number }[] } = await res.json();
  return { state: open ? "open" : "closed", left: Object.fromEntries(items.map((i) => [i.itemId, i.left])) };
}
export function useOrdering(api: string, site: string, login: boolean) {
  const [ordering, set] = useState<Ordering>({ state: login ? "checking" : "closed", left: {} });
  function check() {
    set({ state: "checking", left: {} });
    readOrdering(api, site).then(set, () => set({ state: "failed", left: {} }));
  }
  useEffect(() => {
    if (login) check();
  }, []);
  return [ordering, check] as const;
}

// 장바구니와 내 주문으로 가는 줄. 주문을 그만 받아도 주문한 적이 있으면 내 주문은 볼 수 있다.
export function ShopLinks({ api, site, login, ordering, count, now }: {
  api: string;
  site: string;
  login: boolean;
  ordering: Ordering["state"];
  count: number;
  now?: "cart" | "orders";
}) {
  const [has, set] = useState(false);
  useEffect(() => {
    if (!login || ordering !== "closed") return;
    fetch(`${api}/sites/${encodeURIComponent(site)}/orders`, { credentials: "include", cache: "no-store" })
      .then((res) => (res.ok ? res.json() : { items: [] }))
      .then(({ items }) => set(items.length > 0))
      .catch(() => {});
  }, [login, ordering]);
  const open = ordering === "open";
  if (!open && !has && !now) return null;
  return (
    <nav className={styles.shop} aria-label="주문">
      {(open || now === "cart") && (
        <a href={catalogHref(site, "cart")} aria-current={now === "cart" ? "page" : undefined}>
          장바구니{count > 0 && ` ${count}`}
        </a>
      )}
      <a href={catalogHref(site, "orders")} aria-current={now === "orders" ? "page" : undefined}>내 주문</a>
    </nav>
  );
}

function Quantity({ label, value, most, onChange }: {
  label: string;
  value: number;
  most: number;
  onChange: (value: number) => void;
}) {
  // 남은 수량보다 많이 담겨 있으면 그 수도 보여주고 줄이게 한다.
  const choices = Array.from({ length: Math.min(EACH, most) }, (_, n) => n + 1);
  if (!choices.includes(value)) choices.push(value);
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(Number(e.target.value))}>
      {choices.map((n) => <option key={n} value={n}>{n}개</option>)}
    </select>
  );
}

// 상품 상세의 담기. 팔지 않는 상품이거나 주문을 받지 않으면 아무것도 보여주지 않는다.
export function AddToCart({ site, item, ordering, again, onCount }: {
  site: string;
  item: Item;
  ordering: Ordering;
  again: () => void;
  onCount: (count: number) => void;
}) {
  const [quantity, choose] = useState(1), [said, say] = useState(""), [added, mark] = useState(false);
  const left = ordering.left[item.itemId];
  if (ordering.state === "failed")
    return <div className={styles.buy}>
      <p role="status">주문할 수 있는지 확인하지 못했어요.</p>
      <button type="button" onClick={again}>다시 확인</button>
    </div>;
  if (ordering.state !== "open" || left === undefined) return null;
  if (left < 1) return <p className={styles.soldOut}>품절됐어요.</p>;
  function add() {
    const kept = readCart(site), old = kept.find((k) => k.itemId === item.itemId);
    const most = Math.min(EACH, left);
    mark(false);
    if (!old && kept.length >= KINDS) return say(`장바구니에는 ${KINDS}가지까지 담을 수 있어요.`);
    if ((old?.quantity ?? 0) + quantity > most)
      return say(old
        ? `이미 ${old.quantity}개 담았어요. 모두 ${most}개까지 담을 수 있어요.`
        : `${most}개까지 담을 수 있어요.`);
    const next = old
      ? kept.map((k) => (k === old ? { ...k, quantity: k.quantity + quantity } : k))
      : [...kept, { itemId: item.itemId, quantity }];
    if (!keepCart(site, next)) return say("이 브라우저에서는 장바구니를 쓸 수 없어요. 저장 공간 설정을 확인해 주세요.");
    onCount(next.length);
    mark(true);
    say("장바구니에 담았어요.");
  }
  return (
    <div className={styles.buy}>
      <Quantity label="수량" value={quantity} most={left} onChange={choose} />
      <button type="button" className={styles.main} onClick={add}>장바구니에 담기</button>
      <p role="status">{said} {added && <a href={catalogHref(site, "cart")}>장바구니 보기</a>}</p>
    </div>
  );
}

const REFUSED: Record<string, string> = {
  OUT_OF_STOCK: "방금 남은 수량이 줄었어요. 창을 닫고 장바구니를 확인해 주세요.",
  PRICE_CHANGED: "가격이 바뀌었어요. 창을 닫고 금액을 확인한 뒤 다시 주문해 주세요.",
  ITEM_UNAVAILABLE: "지금은 살 수 없는 상품이 있어요. 창을 닫고 장바구니를 확인해 주세요.",
};

export function Cart({ api, site, style, onLogin, color, photo }: Screen & {
  color?: string;
  photo: (asset: string) => string;
}) {
  const at = `${api}/sites/${encodeURIComponent(site)}`;
  const form = useRef<HTMLDialogElement>(null);
  const [state, move] = useState<"loading" | "failed" | "ready">("loading"),
    [lines, setLines] = useState<Kept[]>([]),
    // 볼 수 없게 된 상품은 없다.
    [found, setFound] = useState<Record<string, Item>>({}),
    [ordering, setOrdering] = useState<Ordering>({ state: "checking", left: {} }),
    // 로그인하지 않았으면 undefined
    [mine, setMine] = useState<Order[]>(),
    // 주문하는 사이 로그인이 끝나도 창과 적은 내용은 남긴다.
    [signed, sign] = useState(false);

  async function load() {
    try {
      const kept = readCart(site);
      const [offer, own, ...replies] = await Promise.all([
        readOrdering(api, site),
        fetch(at + "/orders", { credentials: "include", cache: "no-store" }),
        ...kept.map((k) => fetch(at + "/catalog/" + k.itemId, { cache: "no-store" })),
      ]);
      if ((!own.ok && own.status !== 401) || replies.some((r) => !r.ok && r.status !== 404)) throw Error();
      const items: Item[] = await Promise.all(replies.filter((r) => r.ok).map((r) => r.json()));
      setMine(own.ok ? (await own.json()).items : undefined);
      if (own.ok) sign(true);
      setFound(Object.fromEntries(items.map((i) => [i.itemId, i])));
      setOrdering(offer);
      // 불러오는 사이 바꾼 수량과 뺀 상품을 되돌리지 않는다.
      setLines(readCart(site).filter((k) => kept.some((old) => old.itemId === k.itemId)));
      move("ready");
    } catch {
      move("failed");
    }
  }
  function again() {
    move("loading");
    void load();
  }
  useEffect(() => void load(), []);
  // 다른 탭에서 담은 상품을 지우지 않게 저장된 장바구니도 같은 만큼만 고친다.
  function change(itemId: string, quantity: number) {
    const edit = (kept: Kept[]) =>
      kept.flatMap((k) => (k.itemId !== itemId ? [k] : quantity ? [{ itemId, quantity }] : []));
    keepCart(site, edit(readCart(site)));
    setLines(edit);
  }
  function trouble({ itemId, quantity }: Kept) {
    const left = ordering.left[itemId];
    if (!found[itemId] || left === undefined) return "지금은 살 수 없는 상품이에요. 빼고 주문해 주세요.";
    if (left < 1) return "품절됐어요. 빼고 주문해 주세요.";
    if (quantity > left) return `${left}개만 남았어요. 수량을 줄여 주세요.`;
  }
  const blocked = lines.some(trouble);
  const total = lines.reduce((sum, l) => sum + (found[l.itemId]?.price ?? 0) * l.quantity, 0);
  const twice = mine?.some((o) => waiting(o) && o.items.some((i) => lines.some((l) => l.itemId === i.itemId)));
  return (
    <>
      <main className={styles.catalog} style={style}>
        <ShopLinks api={api} site={site} login ordering={ordering.state} count={lines.length} now="cart" />
        <h1>장바구니</h1>
        {state !== "ready" || !lines.length ? (
          <>
            <p role="status" className={styles.count}>
              {state === "loading" && "불러오고 있어요."}
              {state === "failed" && "장바구니를 불러오지 못했어요. 담은 상품은 그대로 있어요."}
              {state === "ready" && "장바구니가 비어 있어요."}
            </p>
            {state === "failed" && <button type="button" onClick={again}>다시 불러오기</button>}
            {state === "ready" && <a className={styles.reset} href={catalogHref(site)}>상품·서비스 보러 가기</a>}
          </>
        ) : (
          <>
            <ul className={styles.lines}>
              {lines.map((l) => {
                const item = found[l.itemId], name = item?.name ?? "볼 수 없는 상품", wrong = trouble(l);
                return (
                  <li key={l.itemId}>
                    <Photo asset={item?.image ?? null} photo={photo} />
                    <div>
                      {item ? <a href={catalogHref(site, l.itemId)}><b>{name}</b></a> : <b>{name}</b>}
                      {item && <span>{won(item.price)}</span>}
                      {ordering.state === "open" && wrong && <p className={styles.wrong}>{wrong}</p>}
                      <div className={styles.row}>
                        {item && ordering.left[l.itemId] > 0 && (
                          <Quantity label={`${name} 수량`} value={l.quantity} most={ordering.left[l.itemId]}
                            onChange={(quantity) => change(l.itemId, quantity)} />
                        )}
                        <button type="button" aria-label={`${name} 빼기`}
                          onClick={() => change(l.itemId, 0)}>빼기</button>
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
            <p className={styles.total}>모두 <strong>{won(total)}</strong></p>
            {twice && (
              <p className={styles.notice}>
                같은 상품의 결제 대기 주문이 있어요. 새로 주문하면 따로 한 건이 더 생겨요.{" "}
                <a href={catalogHref(site, "orders")}>내 주문 보기</a>
              </p>
            )}
            {ordering.state === "closed" ? (
              <p role="status">지금은 주문을 받지 않아요. 담은 상품은 그대로 있어요.</p>
            ) : mine ? (
              <button type="button" className={styles.main} disabled={blocked}
                onClick={() => form.current?.showModal()}>주문하기</button>
            ) : (
              <button type="button" className={styles.main} onClick={onLogin}>로그인하고 주문하기</button>
            )}
          </>
        )}
      </main>
      {signed && lines.length > 0 && (
        <Apply
          pop={form}
          what="주문"
          done="주문했어요"
          form={{
            title: "주문하기",
            purpose: "주문 확인과 안내",
            submitLabel: blocked ? "주문하기" : `${won(total)} 주문하기`,
            doneMessage: "내 주문으로 이동하고 있어요.",
            fields: FIELDS,
          }}
          // 담은 내용이 그대로면 다시 보내도 한 건만 주문한다.
          version={JSON.stringify(lines.map((l) => [l.itemId, l.quantity, found[l.itemId]?.price]))}
          color={color}
          note="아직 온라인 결제는 준비하고 있어요. 주문하면 상품을 30분 동안 잡아 두고, 그 뒤에는 자동으로 취소돼요."
          // 지난 주문에 적은 값을 채워 둔다. 목록은 최신순이다.
          start={mine?.[0] && { name: mine[0].name, phone: mine[0].phone }}
          send={async ({ answers, consent }, key) => {
            const res = await fetch(at + "/orders", {
              method: "POST",
              credentials: "include",
              headers: { "Content-Type": "application/json", "Idempotency-Key": key },
              body: JSON.stringify({
                items: lines.map((l) => ({ ...l, price: found[l.itemId]?.price ?? 0 })), answers, consent,
              }),
            });
            if (res.ok && waiting(await res.clone().json())) {
              // 주문한 수량만 뺀다. 그사이 다른 탭에서 더 담은 상품과 수량은 남긴다.
              keepCart(site, readCart(site).flatMap((k) => {
                const quantity = k.quantity - (lines.find((l) => l.itemId === k.itemId)?.quantity ?? 0);
                return quantity > 0 ? [{ ...k, quantity }] : [];
              }));
              location.replace(catalogHref(site, "orders") + "&placed=1");
            } else if (res.status !== 422) void load();
            return res;
          }}
          refused={async (res) => {
            if (res.ok && !waiting(await res.json()))
              return "이전 주문은 취소됐어요. 다시 주문하려면 내용을 확인하고 동의해 주세요.";
            if (res.status === 401) return "로그인이 끝났어요. 창을 닫고 다시 로그인해 주세요.";
            if (res.status === 409)
              return REFUSED[(await res.json()).detail] ?? "주문하지 못했어요. 창을 닫고 장바구니를 확인해 주세요.";
          }}
          renew={async () => false}
        />
      )}
    </>
  );
}

export function MyOrders({ api, site, style, login, onLogin }: Screen & { login: boolean }) {
  const at = `${api}/sites/${encodeURIComponent(site)}/orders`;
  const [ordering] = useOrdering(api, site, login);
  const [state, set] = useState<"loading" | "failed" | "signedOut" | "ready">("loading"),
    [items, setItems] = useState<Order[]>([]),
    [next, setNext] = useState<string | null>(null),
    // 취소할지 묻고 있는 주문
    [asking, ask] = useState(""),
    // 묻기를 그만두면 누르던 버튼으로 초점을 돌려준다.
    [asked, remember] = useState(""),
    [busy, lock] = useState(false),
    [said, say] = useState(() => new URLSearchParams(location.search).has("placed") ? "주문했어요." : "");

  async function load(before = "") {
    try {
      const res = await fetch(at + (before && "?before=" + before), { credentials: "include", cache: "no-store" });
      if (res.status === 401) return set("signedOut");
      if (!res.ok) throw Error();
      const page: { items: Order[]; next: string | null } = await res.json();
      setItems((now) => (before ? [...now, ...page.items] : page.items));
      setNext(page.next);
      set("ready");
    } catch {
      if (before) say("주문을 더 불러오지 못했어요. 다시 눌러 주세요.");
      else set("failed");
    }
  }
  useEffect(() => {
    // 주문했다는 안내는 한 번만 보여준다. 새로고침하거나 로그아웃한 뒤에 다시 나오지 않게 한다.
    if (new URLSearchParams(location.search).has("placed")) history.replaceState(null, "", catalogHref(site, "orders"));
    void load();
  }, []);
  async function more() {
    lock(true);
    say("");
    await load(next!);
    lock(false);
  }
  async function cancel(order: string) {
    lock(true);
    say("");
    try {
      const res = await fetch(`${at}/${order}/cancel`, { method: "POST", credentials: "include" });
      if (res.status === 401) return set("signedOut");
      if (!res.ok) throw Error();
      const done: Order = await res.json();
      setItems((now) => now.map((o) => (o.orderId === order ? done : o)));
      say(done.status === "cancelled" ? "주문을 취소했어요." : "이미 시간이 지나 취소된 주문이에요.");
    } catch {
      say("취소됐는지 확인하지 못했어요. 다시 눌러도 한 번만 취소돼요.");
    } finally {
      ask("");
      lock(false);
    }
  }
  return (
    <main className={styles.catalog} style={style}>
      <ShopLinks api={api} site={site} login={login} ordering={ordering.state} count={readCart(site).length} now="orders" />
      <h1>내 주문</h1>
      <p role="status" className={styles.count}>{said}</p>
      {state === "signedOut" ? (
        login ? (
          <>
            <p>주문을 보려면 먼저 로그인해 주세요.</p>
            <button type="button" className={styles.main} onClick={onLogin}>로그인하고 내 주문 보기</button>
          </>
        ) : <p>지금은 로그인을 받지 않아 주문을 볼 수 없어요.</p>
      ) : state === "ready" && items.length ? (
        <ul className={styles.orders}>
          {items.map((o) => (
            <li key={o.orderId}>
              <span>{moment(o.orderedAt)} 주문</span>
              <ul>
                {o.items.map((i) => <li key={i.itemId}><b>{i.name}</b> {won(i.price)} × {i.quantity}개</li>)}
              </ul>
              <strong>{won(o.total)}</strong>
              <span>
                {waiting(o) ? `결제를 기다리고 있어요 · ${moment(o.expiresAt)}까지 상품을 잡아 둬요`
                  : o.status === "cancelled" ? "취소했어요" : "결제 시간이 지나 취소됐어요"}
              </span>
              {waiting(o) && (
                <div className={styles.row}>
                  {asking === o.orderId ? (
                    <>
                      <p>취소하면 잡아 둔 상품이 바로 풀려요. 취소할까요?</p>
                      <button type="button" disabled={busy} autoFocus onClick={() => ask("")}>그대로 두기</button>
                      <button type="button" disabled={busy} onClick={() => void cancel(o.orderId)}>
                        {busy ? "취소하는 중…" : "취소하기"}
                      </button>
                    </>
                  ) : (
                    <button type="button" disabled={busy} autoFocus={asked === o.orderId}
                      onClick={() => { ask(o.orderId); remember(o.orderId); }}
                      aria-label={`${o.items[0].name} ${moment(o.orderedAt)} 주문 취소`}>주문 취소</button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <>
          <p role="status">
            {state === "loading" ? "불러오고 있어요."
              : state === "failed" ? "주문을 불러오지 못했어요." : "아직 주문이 없어요."}
          </p>
          {state === "failed" && (
            <button type="button" onClick={() => { set("loading"); void load(); }}>다시 불러오기</button>
          )}
        </>
      )}
      {state === "ready" && next && <button type="button" disabled={busy} onClick={() => void more()}>더 보기</button>}
    </main>
  );
}
