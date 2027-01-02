"use client";

import { useEffect, useState } from "react";
import { Landing, type Spec } from "@grigo/renderer";
import { me, ownedSites, type Founder, type ModuleState } from "../api";
import { HomeLink } from "../logo";
import { ModuleList, moduleName } from "../modules";
import { forget, TAB } from "../tab";
import { CreatorCenter, ReportForm } from "./creator";
import { marketRequest as api } from "./market-api";
import styles from "./marketplace.module.css";

type Kind = "template" | "article" | "prompt";
type Item = {
  id: string;
  version: number;
  kind: Kind;
  title: string;
  description: string;
  author: string;
  source?: string;
  license: string;
  price: number;
  modules: string[];
  spec?: Spec;
  content?: string;
};
type Product = Item & {
  likes: number;
  liked: boolean;
  requirements: ModuleState[];
};
type Receipt = {
  id: string;
  item: Item;
  refunded: boolean;
  used: boolean;
  siteId?: string;
};
type Market = {
  items: Product[];
  nextOffset?: number;
  balance: number;
  receipts: Receipt[];
  creditHistory: { id: string; amount: number; reason: string; at: string }[];
};
const labels = { template: "템플릿", article: "아티클", prompt: "프롬프트" };
const actions = {
  template: "템플릿 받기",
  article: "글 읽기",
  prompt: "프롬프트 받기",
};

function pendingLocalWork() {
  if (
    [TAB.unsaved, TAB.ask, TAB.fix].some((key) => sessionStorage.getItem(key))
  )
    return true;
  try {
    return JSON.parse(sessionStorage.getItem(TAB.saving) || "[]").length > 0;
  } catch {
    return true;
  }
}

function Preview({ item }: { item: Item }) {
  return (
    <div className={styles.preview}>
      {item.spec ? (
        <div className={styles.mini}>
          <Landing spec={item.spec} />
        </div>
      ) : (
        <div className={styles.paper}>
          <span>{labels[item.kind]}</span>
          <strong>{item.title}</strong>
          <p>{item.description}</p>
        </div>
      )}
    </div>
  );
}

export default function Marketplace() {
  const [founder, setFounder] = useState<Founder | null>();
  const [market, setMarket] = useState<Market>();
  const [filter, setFilter] = useState<Kind | "all">("all");
  const [search, setSearch] = useState("");
  const [popular, setPopular] = useState(false);
  const [section, setSection] = useState<"browse" | "library" | "creator">(
    "browse",
  );
  const [creatorVisited, setCreatorVisited] = useState(false);
  const [selected, setSelected] = useState<Item>();
  const [received, setReceived] = useState<Receipt>();
  const [fields, setFields] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function load() {
    const first = await api<Market>();
    const items = [...first.items];
    let next = first.nextOffset;
    for (let pages = 0; next !== undefined && pages < 20; pages++) {
      const page = await api<Market>(`?limit=200&offset=${next}`);
      items.push(...page.items);
      next = page.nextOffset;
    }
    setMarket({ ...first, items, nextOffset: next });
  }
  async function init() {
    setError("");
    try {
      const user = await me();
      setFounder(user);
      if (user) await load();
    } catch {
      setError("마켓을 불러오지 못했어요. 다시 열어 주세요.");
    }
  }
  useEffect(() => {
    void init();
  }, []);
  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : "다시 시도해 주세요.");
    } finally {
      setBusy(false);
    }
  }
  function owned(item: Item) {
    return market?.receipts.find(
      (receipt) =>
        !receipt.refunded &&
        receipt.item.id === item.id &&
        receipt.item.version === item.version,
    );
  }
  function open(item: Item, receipt?: Receipt) {
    const existing = receipt || owned(item);
    setSelected(existing?.item || item);
    setReceived(existing);
    setFields({});
    setError("");
  }
  function receive(item: Item) {
    void run(async () => {
      const storage = `grigo-market-receive:${founder?.userId}:${item.id}:${item.version}`;
      const key = sessionStorage.getItem(storage) || crypto.randomUUID();
      sessionStorage.setItem(storage, key);
      let receipt = await api<Receipt>(
        `/items/${item.id}/receive`,
        { version: item.version },
        key,
      );
      sessionStorage.removeItem(storage);
      if (item.kind === "article" && !item.price && !receipt.used)
        receipt = await api<Receipt>(`/receipts/${receipt.id}/use`, {});
      setReceived(receipt);
      setSelected(receipt.item);
      await load();
    });
  }
  function useReceipt(receipt: Receipt) {
    void run(async () => {
      const used = await api<Receipt>(`/receipts/${receipt.id}/use`, {});
      setReceived(used);
      setSelected(used.item);
      await load();
    });
  }
  function openSite(receipt: Receipt) {
    if (!founder || !receipt.siteId) return;
    if (
      sessionStorage.getItem("grigo-workspace") === receipt.siteId &&
      sessionStorage.getItem(TAB.user) === founder.userId
    ) {
      location.href = "/#make";
      return;
    }
    if (pendingLocalWork()) {
      setError(
        "저장하지 못한 편집이 있어요. 기존 제작 화면에서 저장한 뒤 새 초안을 열어 주세요.",
      );
      return;
    }
    forget();
    sessionStorage.setItem(TAB.user, founder.userId);
    sessionStorage.setItem("grigo-selected-site", receipt.siteId);
    sessionStorage.setItem("grigo-market-site", receipt.siteId);
    location.href = "/#make";
  }
  const variables = [
    ...new Set(
      Array.from(
        (received?.item.content || "").matchAll(/\{([^}]+)\}/g),
        (match) => match[1],
      ),
    ),
  ];
  function copyPrompt() {
    if (!founder || !received?.item.content) return;
    const content = received.item.content;
    void run(async () => {
      if (pendingLocalWork())
        throw new Error(
          "저장하지 못한 편집이 있어요. 기존 제작 화면에서 완료한 뒤 복사해 주세요.",
        );
      const sourceSite = new URLSearchParams(location.search).get("site");
      if (sourceSite) {
        if (!(await ownedSites()).some((site) => site.siteId === sourceSite)) {
          throw new Error(
            "이 사이트를 열 수 없어요. 내 사이트에서 마켓을 다시 열어 주세요.",
          );
        }
        const previous = sessionStorage.getItem("grigo-workspace");
        if (
          sessionStorage.getItem(TAB.user) !== founder.userId ||
          (previous && previous !== sourceSite)
        )
          forget();
        sessionStorage.setItem(TAB.user, founder.userId);
        sessionStorage.setItem("grigo-selected-site", sourceSite);
        sessionStorage.setItem("grigo-market-site", sourceSite);
      }
      const text = content.replace(
        /\{([^}]+)\}/g,
        (_, key) => fields[key] || "",
      );
      sessionStorage.setItem(
        "grigo-market-prompt",
        JSON.stringify({ user: founder.userId, text }),
      );
      location.href = "/";
    });
  }
  const items = (market?.items || []).filter(
    (item) =>
      (filter === "all" || item.kind === filter) &&
      `${item.title} ${item.description} ${item.author}`
        .toLowerCase()
        .includes(search.trim().toLowerCase()),
  );
  // 받은 버전이 지금 상품과 다르면 상태를 알 수 없어 이름만 보여준다.
  const needs = market?.items.find(
    (item) => item.id === selected?.id && item.version === selected.version,
  )?.requirements;
  if (popular) items.sort((a, b) => b.likes - a.likes);
  return (
    <main className={styles.screen}>
      <header className={styles.header}>
        <HomeLink href="/" />
        <nav>
          <a href="/">사이트 만들기</a>
          {market && (
            <button
              className="g-btn"
              onClick={() => {
                setSection("library");
                setSelected(undefined);
              }}
            >
              보유 크레딧 {market.balance}
            </button>
          )}
        </nav>
      </header>
      <section className={styles.body}>
        <div className={styles.heading}>
          <div>
            <h1>마켓</h1>
            <p>사이트 제작에 도움이 되는 템플릿, 글과 프롬프트를 만나보세요.</p>
          </div>
          <div className={styles.tabs}>
            <button
              className="g-btn"
              aria-pressed={section === "browse"}
              onClick={() => {
                setSection("browse");
                setSelected(undefined);
                if (founder && section !== "browse") void run(load);
              }}
            >
              탐색
            </button>
            <button
              className="g-btn"
              aria-pressed={section === "library"}
              onClick={() => {
                setSection("library");
                setSelected(undefined);
              }}
            >
              내 보관함
            </button>
            {founder && (
              <button
                className="g-btn"
                aria-pressed={section === "creator"}
                onClick={() => {
                  setCreatorVisited(true);
                  setSection("creator");
                  setSelected(undefined);
                }}
              >
                제작자 센터
              </button>
            )}
          </div>
        </div>
        {error && section !== "creator" && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        {founder === null && (
          <div className={styles.empty}>
            <p>마켓은 로그인 후 이용할 수 있어요.</p>
            <a href="/#login" className="g-btn g-btn--primary">
              로그인
            </a>
          </div>
        )}
        {!market && founder !== null && section !== "creator" && (
          <div className={styles.empty}>
            {error ? (
              <button className="g-btn" onClick={() => void init()}>
                다시 시도
              </button>
            ) : (
              "마켓을 불러오는 중…"
            )}
          </div>
        )}
        {creatorVisited && founder && (
          <div hidden={section !== "creator"}>
            <CreatorCenter key={founder.userId} founder={founder} />
          </div>
        )}
        {section === "creator" ? null : market && selected ? (
          <section className={styles.detail}>
            <button
              className="g-btn"
              onClick={() => {
                setSelected(undefined);
                setReceived(undefined);
              }}
            >
              ← 목록
            </button>
            <div className={styles.detailGrid}>
              <Preview item={selected} />
              <div className={styles.info}>
                <span>{labels[selected.kind]}</span>
                <h2>{selected.title}</h2>
                <p>{selected.description}</p>
                <dl>
                  <dt>제작자·출처</dt>
                  <dd>
                    {selected.source && selected.source !== selected.author
                      ? `${selected.author} · ${selected.source}`
                      : selected.author}
                  </dd>
                  <dt>사용 범위</dt>
                  <dd>{selected.license}</dd>
                  <dt>받은 버전</dt>
                  <dd>{selected.version}</dd>
                  <dt>필요 기능</dt>
                  <dd>
                    {needs?.length ? (
                      <ModuleList
                        modules={needs}
                        setup={() => "받은 뒤 설정해요"}
                      />
                    ) : (
                      selected.modules.map(moduleName).join(", ") || "없어요"
                    )}
                  </dd>
                  <dt>가격</dt>
                  <dd>
                    {selected.price ? `${selected.price} 크레딧` : "무료"}
                  </dd>
                </dl>
                {!!needs?.length && !received?.used && !received?.refunded && (
                  <p className={styles.needs}>
                    {needs.some((m) => m.state === "unsupported")
                      ? "지금은 쓸 수 없는 기능이 있어 이 템플릿으로 만든 사이트를 공개할 수 없어요. 다른 템플릿을 골라 주세요."
                      : "받기만 해서는 기능이 켜지지 않고 추가 크레딧도 들지 않아요. 새 초안에서 필요한 기능을 켠 뒤 공개할 수 있어요."}
                  </p>
                )}
                {!received && (
                  <button
                    className="g-btn g-btn--primary"
                    disabled={busy}
                    onClick={() => receive(selected)}
                  >
                    {selected.price
                      ? `${selected.price} 크레딧으로 받기`
                      : actions[selected.kind]}
                  </button>
                )}
                {received?.refunded && <p>환불한 상품이에요.</p>}
                {received && !received.refunded && !received.used && (
                  <div className={styles.prompt}>
                    {selected.kind === "template" && (
                      <p>내 사이트에 새 비공개 초안 1개를 만들어요.</p>
                    )}
                    {!!selected.price && (
                      <p>사용을 시작하면 환불할 수 없어요.</p>
                    )}
                    <button
                      className="g-btn g-btn--primary"
                      disabled={busy}
                      onClick={() => useReceipt(received)}
                    >
                      {selected.kind === "template"
                        ? "새 초안 만들기"
                        : selected.kind === "article"
                          ? "글 열기"
                          : "프롬프트 열기"}
                    </button>
                  </div>
                )}
                {received && !received.refunded && received.siteId && (
                  <button
                    className="g-btn g-btn--primary"
                    onClick={() => openSite(received)}
                  >
                    기존 초안 열기
                  </button>
                )}
                {received &&
                  !received.refunded &&
                  received.used &&
                  selected.kind === "article" && (
                    <p className={styles.content}>{received.item.content}</p>
                  )}
                {received &&
                  !received.refunded &&
                  received.used &&
                  selected.kind === "prompt" && (
                    <div className={styles.prompt}>
                      <p>{received.item.content}</p>
                      {variables.map((key) => (
                        <label key={key}>
                          {key}
                          <input
                            value={fields[key] || ""}
                            onChange={(e) =>
                              setFields({ ...fields, [key]: e.target.value })
                            }
                          />
                        </label>
                      ))}
                      <button
                        className="g-btn g-btn--primary"
                        disabled={
                          busy || variables.some((key) => !fields[key]?.trim())
                        }
                        onClick={copyPrompt}
                      >
                        AI 입력창에 복사
                      </button>
                    </div>
                  )}
                {founder && (
                  <ReportForm
                    key={selected.id}
                    itemId={selected.id}
                    founder={founder}
                  />
                )}
              </div>
            </div>
          </section>
        ) : market && section === "library" ? (
          <div className={styles.library}>
            <section>
              <h2>받은 콘텐츠</h2>
              {!market.receipts.length && <p>아직 받은 콘텐츠가 없어요.</p>}
              {market.receipts.map((receipt) => (
                <div className={styles.row} key={receipt.id}>
                  <button onClick={() => open(receipt.item, receipt)}>
                    {receipt.item.title} · v{receipt.item.version}
                  </button>
                  <span>
                    {receipt.refunded
                      ? "환불 완료"
                      : receipt.item.price
                        ? `${receipt.item.price} 크레딧`
                        : "무료"}
                  </span>
                  {!receipt.refunded &&
                    !receipt.used &&
                    !!receipt.item.price && (
                      <button
                        className="g-btn"
                        disabled={busy}
                        onClick={() =>
                          void run(async () => {
                            await api(`/receipts/${receipt.id}/refund`, {});
                            await load();
                          })
                        }
                      >
                        환불
                      </button>
                    )}
                </div>
              ))}
            </section>
            <section>
              <h2>크레딧 내역</h2>
              <strong>{market.balance} 크레딧</strong>
              {[...market.creditHistory]
                .sort((a, b) => b.at.localeCompare(a.at))
                .map((entry) => (
                  <div className={styles.row} key={entry.id}>
                    <span>{entry.reason}</span>
                    <span>
                      {entry.amount > 0 ? "+" : ""}
                      {entry.amount}
                    </span>
                  </div>
                ))}
            </section>
          </div>
        ) : (
          market && (
            <>
              <div className={styles.tools}>
                <label className={styles.search}>
                  <span>검색</span>
                  <input
                    placeholder="어떤 콘텐츠를 찾으세요?"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </label>
                <select
                  aria-label="정렬"
                  value={popular ? "popular" : "latest"}
                  onChange={(e) => setPopular(e.target.value === "popular")}
                >
                  <option value="latest">최신순</option>
                  <option value="popular">인기순</option>
                </select>
              </div>
              <div className={styles.filters}>
                {(["all", "template", "article", "prompt"] as const).map(
                  (kind) => (
                    <button
                      className="g-btn"
                      aria-pressed={filter === kind}
                      key={kind}
                      onClick={() => setFilter(kind)}
                    >
                      {kind === "all" ? "전체" : labels[kind]}
                    </button>
                  ),
                )}
              </div>
              <div className={styles.grid}>
                {items.map((item) => (
                  <article className={styles.card} key={item.id}>
                    <button
                      className={styles.cardLink}
                      onClick={() => open(item)}
                    >
                      <Preview item={item} />
                      <div className={styles.cardText}>
                        <small>
                          {labels[item.kind]} · {item.author}
                          {owned(item) && " · 받은 콘텐츠"}
                        </small>
                        <h2>{item.title}</h2>
                        <p>{item.description}</p>
                      </div>
                    </button>
                    <div className={styles.cardBottom}>
                      <strong>
                        {item.price ? `${item.price} 크레딧` : "무료"}
                      </strong>
                      <button
                        className="g-btn"
                        aria-label={`${item.title} 좋아요`}
                        aria-pressed={item.liked}
                        disabled={busy}
                        onClick={() =>
                          void run(async () => {
                            await api(`/items/${item.id}/like`, {
                              liked: !item.liked,
                            });
                            await load();
                          })
                        }
                      >
                        {item.liked ? "♥" : "♡"} {item.likes}
                      </button>
                    </div>
                  </article>
                ))}
              </div>
              {!items.length && (
                <p className={styles.empty}>
                  찾는 콘텐츠가 없어요. 다른 말로 검색해 보세요.
                </p>
              )}
            </>
          )
        )}
      </section>
    </main>
  );
}
