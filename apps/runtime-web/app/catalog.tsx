import { useEffect, useState } from "react";
import { actionColors } from "@grigo/renderer";
import styles from "./catalog.module.css";
import { AddToCart, Cart, MyOrders, type Ordering, readCart, ShopLinks, useOrdering } from "./orders";

export type Item = {
  itemId: string;
  name: string;
  description: string;
  price: number;
  category: string | null;
  image: string | null;
};
type Found = { items: Item[]; total: number; next: number | null; categories: string[] };
const SORTS = { new: "최신순", priceAsc: "낮은 가격순", priceDesc: "높은 가격순", name: "이름순" };

export const won = (price: number) => (price ? price.toLocaleString("ko-KR") + "원" : "무료");

// 조건과 상품을 모두 주소에 둔다. 링크로 나누거나 뒤로 가도 같은 화면이 나온다.
// item 자리에 cart는 장바구니, orders는 내 주문이다.
export function catalogHref(site: string, item = "1") {
  return "/?" + new URLSearchParams({ site, products: item });
}

// 주소는 손으로 고칠 수 있으므로 서버가 받는 값만 남긴다.
function conditions(search: string) {
  const params = new URLSearchParams(search);
  const text = (name: string, most: number) => (params.get(name) ?? "").trim().slice(0, most);
  const number = (name: string) => (/^\d{1,11}$/.test(params.get(name) ?? "") ? params.get(name)! : "");
  const sort = params.get("sort") ?? "";
  return {
    q: text("q", 100),
    category: text("category", 30),
    minPrice: number("minPrice"),
    maxPrice: number("maxPrice"),
    sort: Object.hasOwn(SORTS, sort) ? sort : "new",
  };
}

type Shown = {
  api: string;
  site: string;
  name?: string;
  color?: string;
  photo: (asset: string) => string;
  // 방문자 로그인을 받는 사이트만 주문을 받는다.
  login?: boolean;
  onLogin?: () => void;
};

export function Catalog({ login = false, onLogin = () => {}, ...shown }: Shown) {
  const [item] = useState(() => new URLSearchParams(location.search).get("products") || "1");
  const screen = { api: shown.api, site: shown.site, style: actionColors(shown.color ?? ""), onLogin };
  if (item === "cart") return <Cart {...screen} color={shown.color} photo={shown.photo} />;
  if (item === "orders") return <MyOrders {...screen} login={login} />;
  return <Products {...shown} login={login} item={item} />;
}

function Products({ api, site, name, color, photo, login, item }: Shown & { login: boolean; item: string }) {
  const at = `${api}/sites/${encodeURIComponent(site)}/catalog`;
  const [ordering, again] = useOrdering(api, site, login);
  const [count, recount] = useState(() => readCart(site).length);
  return (
    <main className={styles.catalog} style={actionColors(color ?? "")}>
      <ShopLinks api={api} site={site} login={login} ordering={ordering.state} count={count} />
      {item === "1"
        ? <List at={at} site={site} photo={photo} />
        : <Detail at={at} site={site} item={item} name={name} photo={photo}
            ordering={ordering} again={again} onCount={recount} />}
    </main>
  );
}

function List({ at, site, photo }: { at: string; site: string; photo: (asset: string) => string }) {
  const [asked] = useState(() => conditions(location.search));
  const [found, set] = useState<Found>();
  const [state, move] = useState<"loading" | "failed" | "ready">("loading");
  const narrowed = !!(asked.category || asked.minPrice || asked.maxPrice);
  // 좁은 화면에서는 필터를 접어 두고, 이미 건 조건이 있으면 펼친다.
  const [open] = useState(() => narrowed || innerWidth >= 720);

  async function load(offset = 0) {
    move("loading");
    try {
      const query = new URLSearchParams(Object.entries(asked).filter(([, value]) => value));
      query.set("offset", String(offset));
      const res = await fetch(at + "?" + query, { cache: "no-store" });
      if (!res.ok) throw Error();
      const page: Found = await res.json();
      // 더 보는 사이에 상품이 늘면 앞에서 본 것이 밀려 다시 올 수 있다.
      set((now) => offset && now
        ? { ...page, items: [...now.items, ...page.items.filter((i) => !now.items.some((old) => old.itemId === i.itemId))] }
        : page);
      move("ready");
    } catch {
      move("failed");
    }
  }
  useEffect(() => void load(), []);

  // 고른 분류의 상품이 모두 사라져도 지금 건 조건은 보여준다.
  const categories = [...new Set([...(found?.categories ?? []), ...(asked.category ? [asked.category] : [])])];
  return (
    <>
      <h1>상품·서비스</h1>
      <form role="search" className={styles.search}>
        <input type="hidden" name="site" value={site} />
        <input type="hidden" name="products" value="1" />
        <div className={styles.words}>
          <input type="search" name="q" aria-label="검색어" placeholder="이름이나 설명으로 찾기"
            maxLength={100} defaultValue={asked.q} />
          <button type="submit">검색</button>
        </div>
        <details open={open}>
          <summary>분류·가격·정렬</summary>
          <div className={styles.filters}>
            {/* 분류를 받은 뒤에 고른 값이 선택되도록 다시 만든다. */}
            <label key={found ? "ready" : "waiting"}>분류
              <select name="category" defaultValue={asked.category}>
                <option value="">전체</option>
                {categories.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </label>
            <label>최소 가격(원)
              <input type="number" name="minPrice" min={0} max={99999999999} inputMode="numeric" defaultValue={asked.minPrice} />
            </label>
            <label>최대 가격(원)
              <input type="number" name="maxPrice" min={0} max={99999999999} inputMode="numeric" defaultValue={asked.maxPrice} />
            </label>
            <label>정렬
              <select name="sort" defaultValue={asked.sort}>
                {Object.entries(SORTS).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
              </select>
            </label>
            <button type="submit">적용</button>
          </div>
        </details>
      </form>
      <p role="status" className={styles.count}>
        {state === "ready" && found && found.total > 0 && `${found.total.toLocaleString("ko-KR")}개`}
        {state === "loading" && "불러오고 있어요."}
        {state === "failed" && "상품을 불러오지 못했어요."}
        {state === "ready" && !found?.total && (asked.q || narrowed
          ? "조건에 맞는 상품이 없어요."
          : "아직 올라온 상품이 없어요.")}
      </p>
      {state === "failed" && <button type="button" onClick={() => void load(found?.next ?? 0)}>다시 불러오기</button>}
      {(asked.q || narrowed) && <a className={styles.reset} href={catalogHref(site)}>조건 지우고 모두 보기</a>}
      <ul className={styles.cards}>
        {found?.items.map((i) => (
          <li key={i.itemId}>
            <a href={catalogHref(site, i.itemId)}>
              <Photo asset={i.image} photo={photo} />
              {i.category && <span>{i.category}</span>}
              <b>{i.name}</b>
              <strong>{won(i.price)}</strong>
            </a>
          </li>
        ))}
      </ul>
      {state === "ready" && found?.next != null && (
        <button type="button" onClick={() => void load(found.next!)}>더 보기</button>
      )}
    </>
  );
}

function Detail({ at, site, item, name, photo, ordering, again, onCount }: {
  at: string;
  site: string;
  item: string;
  name?: string;
  photo: (asset: string) => string;
  ordering: Ordering;
  again: () => void;
  onCount: (count: number) => void;
}) {
  const [found, set] = useState<Item>();
  const [state, move] = useState<"loading" | "failed" | "gone">("loading");
  function load() {
    move("loading");
    fetch(at + "/" + encodeURIComponent(item), { cache: "no-store" })
      .then(async (res) => {
        // 숨기거나 지운 상품은 404, 잘못 적은 번호는 422다.
        if (res.status === 404 || res.status === 422) return move("gone");
        if (!res.ok) throw Error();
        set(await res.json());
      })
      .catch(() => move("failed"));
  }
  useEffect(load, []);
  useEffect(() => {
    if (found) document.title = [found.name, name].filter(Boolean).join(" · ");
  }, [found, name]);
  return (
    <>
      <a className={styles.reset} href={catalogHref(site)}>← 상품·서비스 모두 보기</a>
      {found ? (
        <article className={styles.detail}>
          <Photo asset={found.image} photo={photo} />
          <div>
            {found.category && <span>{found.category}</span>}
            <h1>{found.name}</h1>
            <strong>{won(found.price)}</strong>
            {found.description && <p>{found.description}</p>}
            <AddToCart site={site} item={found} ordering={ordering} again={again} onCount={onCount} />
          </div>
        </article>
      ) : (
        <p role="status" className={styles.count}>
          {state === "loading" && "불러오고 있어요."}
          {state === "gone" && "지금은 볼 수 없는 상품이에요."}
          {state === "failed" && "상품을 불러오지 못했어요."}
        </p>
      )}
      {state === "failed" && <button type="button" onClick={load}>다시 불러오기</button>}
    </>
  );
}

// 이름이 바로 옆에 있어 사진은 꾸밈으로 둔다. 사진이 없거나 못 읽어도 카드 높이는 같다.
export function Photo({ asset, photo }: { asset: string | null; photo: (asset: string) => string }) {
  const [broken, fail] = useState(false);
  return (
    <div className={styles.photo}>
      {asset && !broken && <img src={photo(asset)} alt="" loading="lazy" onError={() => fail(true)} />}
    </div>
  );
}
