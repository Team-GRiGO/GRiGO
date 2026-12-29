import { useEffect, useRef, useState } from "react";
import { Landing, offline } from "@grigo/renderer";
import {
  reopen,
  unpublish,
  addressOf,
  createPage,
  listPages,
  ownerUrl,
  report,
  statusOf,
  type Founder,
  type ManagedPage,
  type Report,
} from "./api";
import { HomeLink, nameOf } from "./logo";
import { TakeDown } from "./publish";

import "./dashboard.css";

const labels = { live: "공개 중", never: "공개 전", unpublished: "공개 중단" };
const dateOf = new Intl.DateTimeFormat("ko-KR", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Seoul",
});
const idOf = (page: ManagedPage) => page.siteId.replace(/^founder-/, "");

function Visits({ data }: { data: Report }) {
  const days = data.dailyVisitors.slice(-7);
  const max = Math.max(1, ...days);
  return (
    <div className="page-visits">
      <div>
        <small>최근 7일 방문 수 · 예시</small>
        <strong>
          {days.reduce((sum, day) => sum + day, 0).toLocaleString("ko-KR")}회
        </strong>
      </div>
      <div className="page-bars" aria-hidden="true">
        {days.map((day, index) => (
          <span key={index} style={{ height: (100 * day) / max + "%" }} />
        ))}
      </div>
    </div>
  );
}

export function Dashboard({
  founder,
  primary,
  onAnalysis,
  onExpire,
}: {
  founder: Founder;
  primary: string;
  onAnalysis: () => void;
  onExpire: () => void;
}) {
  const [pages, setPages] = useState<ManagedPage[]>();
  const [data, setData] = useState<Report | null>();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const takeDown = useRef<HTMLDialogElement>(null);
  const [target, setTarget] = useState<ManagedPage>();
  const [changing, setChanging] = useState(false);
  const request = useRef<{ name: string; key: string }>(null);

  useEffect(() => {
    if (!primary) return;
    let active = true;
    listPages(primary)
      .then((list) => {
        if (active) setPages(list);
      })
      .catch((e) => {
        if (!active) return;
        if (statusOf(e) === 401) onExpire();
        else setError("페이지 목록을 불러오지 못했어요.");
      });
    if (primary === "b")
      report(primary)
        .then((result) => {
          if (active) setData(result);
        })
        .catch(() => {
          if (active) setData(null);
        });
    return () => {
      active = false;
    };
  }, [primary]);

  async function add(name: string) {
    if (saving || !name) return;
    if (request.current?.name !== name)
      request.current = { name, key: crypto.randomUUID() };
    setSaving(true);
    setError("");
    try {
      const page = await createPage(primary, name, request.current.key);
      setPages((current) => [...(current ?? []), page]);
      setFilter("all");
      setQuery("");
      dialog.current?.close();
      request.current = null;
    } catch (e) {
      if (statusOf(e) === 401) onExpire();
      else setError("페이지를 추가하지 못했어요. 다시 시도해 주세요.");
    } finally {
      setSaving(false);
    }
  }

  async function visibility(page: ManagedPage) {
    setChanging(true);
    setError("");
    const site = idOf(page);
    try {
      const until = page.status === "live" ? await unpublish(site) : await reopen(site);
      if (page.status === "unpublished" && until) {
        setError("다시 열 수 없어요. 관리 화면에서 공개 상태를 확인해 주세요.");
        return;
      }
      setPages((current) =>
        current?.map((item) =>
          item.siteId === page.siteId
            ? {
                ...item,
                status: page.status === "live" ? "unpublished" : "live",
                reopenUntil: until || null,
              }
            : item,
        ),
      );
    } catch (e) {
      if (statusOf(e) === 401) return onExpire();
      if (page.status === "live") throw e;
      setError("다시 열지 못했어요. 새로고침해서 공개 상태를 확인해 주세요.");
    } finally {
      setChanging(false);
    }
  }

  const shown = pages?.filter(
    (page) =>
      (filter === "all" || page.status === filter) &&
      page.name.toLowerCase().includes(query.trim().toLowerCase()),
  );
  return (
    <div className="dashboard">
      <header className="g-nav">
        <HomeLink href="/" />
        <span>{nameOf(founder)}</span>
      </header>
      <main>
        <div className="page-heading">
          <h1>내 페이지 {pages && <span>{pages.length}</span>}</h1>
          {pages && !offline && (
            <button
              className="g-btn g-btn--primary g-btn--md"
              onClick={() => dialog.current?.showModal()}
            >
              + 새 페이지
            </button>
          )}
        </div>
        {!primary ? (
          <p>계정에 연결된 사이트가 없어요.</p>
        ) : !pages ? (
          <p role="status">
            {error || "페이지를 불러오는 중이에요."}
            {error && (
              <button className="g-btn" onClick={() => location.reload()}>
                다시 시도
              </button>
            )}
          </p>
        ) : (
          <>
            <div className="page-tools">
              <div className="page-filters">
                {Object.entries({ all: "전체", ...labels }).map(
                  ([key, label]) => (
                    <button
                      key={key}
                      className="g-btn"
                      aria-pressed={key === filter}
                      onClick={() => setFilter(key)}
                    >
                      {label}{" "}
                      {key === "all"
                        ? pages.length
                        : pages.filter((p) => p.status === key).length}
                    </button>
                  ),
                )}
              </div>
              <input
                type="search"
                aria-label="페이지 검색"
                placeholder="페이지 이름 검색"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
            {error && !dialog.current?.open && <p role="alert">{error}</p>}
            {!shown?.length && (
              <p role="status">조건에 맞는 페이지가 없어요.</p>
            )}
            <ul className="page-list">
              {shown?.map((page) => {
                const site = idOf(page);
                return (
                  <li key={site}>
                    <div className="page-preview" inert aria-hidden="true">
                      {page.preview ? (
                        <Landing spec={page.preview} label={site === "b" ? page.releaseId ?? "" : page.status === "live" ? "LIVE" : page.releaseId ? "OFFLINE" : "DRAFT"} />
                      ) : (
                        <div className="page-empty">
                          <span>+</span>
                          <small>페이지를 만들면 미리보기가 표시돼요</small>
                        </div>
                      )}
                    </div>
                    <div className="page-info">
                      <h2>{page.name}</h2>
                      <span
                        className="page-status"
                        data-live={page.status === "live"}
                      >
                        {labels[page.status]}
                      </span>
                      {page.releaseId && <small className="page-address" title={addressOf(site)}>
                        {addressOf(site)}
                      </small>}
                      {page.updatedAt && <small>최근 수정 {dateOf.format(new Date(page.updatedAt))}</small>}
                      {page.reopenUntil && <small>다시 열기 기한 {dateOf.format(new Date(page.reopenUntil))}</small>}
                      <small>
                        {page.publishing
                          ? "공개 처리 중"
                          : page.releaseId
                            ? site === "b" ? "공개본 " + page.releaseId : "마지막 공개본"
                            : page.hasDraft
                              ? "초안 저장됨"
                              : "제작 전"}
                      </small>
                    </div>
                    {site === "b" && data ? (
                      <Visits data={data} />
                    ) : site === "b" ? (
                      <small>{data === null ? "방문 수 조회 실패" : "방문 수 확인 중"}</small>
                    ) : null}
                    <div className="page-actions">
                      {page.status === "live" && (
                        <a
                          className="g-btn"
                          href={ownerUrl(addressOf(site))}
                          target="_blank"
                          rel="noreferrer"
                        >
                          공개 페이지 ↗
                        </a>
                      )}
                      {site !== "b" && !offline && page.status !== "never" && (
                        <button
                          className="g-btn"
                          disabled={changing || page.publishing ||
                            (!!page.reopenUntil && Date.parse(page.reopenUntil) <= Date.now())}
                          onClick={() => {
                            if (page.status === "unpublished")
                              return visibility(page);
                            setTarget(page);
                            takeDown.current?.showModal();
                          }}
                        >
                          {page.status === "live" ? "공개 내리기" : "다시 열기"}
                        </button>
                      )}
                      {site === "b" ? (
                        <button
                          className="g-btn g-btn--live"
                          onClick={onAnalysis}
                        >
                          분석 보기
                        </button>
                      ) : (
                        <a
                          className="g-btn g-btn--live"
                          href={
                            site === primary
                              ? "/#make"
                              : "?page=" + site + "#make"
                          }
                        >
                          {page.hasDraft || page.releaseId
                            ? "관리하기"
                            : "제작 시작"}
                        </a>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </main>
      <TakeDown
        pop={takeDown}
        title={target?.name}
        onTakeDown={async () => {
          if (target) await visibility(target);
        }}
      />
      <dialog
        ref={dialog}
        aria-labelledby="new-page-title"
        onCancel={(e) => {
          if (saving) e.preventDefault();
        }}
        onClose={() => {
          setError("");
          dialog.current?.querySelector("form")?.reset();
        }}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            add(String(new FormData(e.currentTarget).get("name")).trim());
          }}
        >
          <h2 id="new-page-title">새 페이지</h2>
          <label htmlFor="page-name">관리용 이름</label>
          <input
            id="page-name"
            name="name"
            required
            maxLength={60}
            pattern=".*\S.*"
            autoFocus
            disabled={saving}
          />
          {error && <p role="alert">{error}</p>}
          <div className="page-actions">
            <button
              type="button"
              className="g-btn"
              disabled={saving}
              onClick={() => dialog.current?.close()}
            >
              취소
            </button>
            <button className="g-btn g-btn--primary" disabled={saving}>
              {saving ? "추가 중…" : "추가하기"}
            </button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
