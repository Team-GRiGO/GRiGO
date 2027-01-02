import { useEffect, useRef, useState } from "react";
import type { PageKind, Spec } from "@grigo/renderer";
import {
  createSite,
  domainPublishing,
  localPageLinks,
  ownedSites,
  PAGE_LINKS_PAUSED,
  publication,
  sitePages,
  siteImageIssue,
  detailOf,
  statusOf,
  stockPhotoIssue,
  type ExtraPage,
  type Founder,
  type Workspace,
} from "./api";
import { useEditor } from "./editor";
import { newPageId, PageKindField, validPagePath } from "./page-links";
import { forget, TAB } from "./tab";

const selection = "grigo-selected-site";

// Revalidate the last selection against the current account before loading a draft.
export async function selectedFounder(founder: Founder) {
  if (
    (!domainPublishing && !sessionStorage.getItem("grigo-market-site")) ||
    sessionStorage.getItem(TAB.user) !== founder.userId
  ) {
    sessionStorage.removeItem(selection);
    sessionStorage.removeItem("grigo-market-site");
    return founder;
  }
  const previous = sessionStorage.getItem(selection);
  if (!previous || previous === founder.siteId) return founder;
  const sites = await ownedSites();
  if (sites.some((item) => item.siteId === previous))
    return { ...founder, siteId: previous };
  sessionStorage.removeItem(selection);
  sessionStorage.removeItem("grigo-market-site");
  return founder;
}

function SiteStatus({ siteId }: { siteId: string }) {
  const [label, setLabel] = useState("확인 중");
  useEffect(() => {
    let current = true;
    publication(siteId.replace(/^founder-/, ""))
      .then(({ status }) => {
        if (current) setLabel({ live: "공개 중", never: "공개 전", unpublished: "공개 중지" }[status]);
      })
      .catch(() => { if (current) setLabel("상태 확인 실패"); });
    return () => { current = false; };
  }, [siteId]);
  return <small>{label}</small>;
}

export function SitePicker({
  founder,
  flush,
}: {
  founder: Founder;
  flush: () => Promise<boolean>;
}) {
  const [sites, setSites] = useState<Workspace[]>();
  const [error, fail] = useState("");
  const [busy, lock] = useState(false);
  const [name, setName] = useState("");
  const key = useRef("");
  useEffect(() => {
    ownedSites()
      .then(setSites)
      .catch(() => fail("사이트 목록을 불러오지 못했어요. 다시 열어 주세요."));
  }, []);
  async function select(siteId?: string) {
    if (busy || (!siteId && /[<>]/.test(name))) return;
    lock(true);
    fail("");
    try {
      if (!(await flush())) {
        fail("저장하지 못한 변경이 있어요. 편집 화면에서 확인해 주세요.");
        return;
      }
      if (!siteId && sites && sites.length >= 10) {
        fail("계정당 사이트는 10개까지 만들 수 있어요.");
        return;
      }
      if (!siteId) {
        key.current ||= crypto.randomUUID();
        siteId = (await createSite(name.trim(), key.current)).siteId;
      }
      forget();
      sessionStorage.setItem(TAB.user, founder.userId);
      sessionStorage.setItem(selection, siteId);
      history.replaceState(null, "", "#make");
      location.reload();
    } catch {
      fail("사이트를 열지 못했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      lock(false);
    }
  }
  return (
    <section className="workspace-picker">
      <h2>내 사이트</h2>
      {sites?.map(({ name, siteId }) => (
        <button
          key={siteId}
          type="button"
          disabled={busy || siteId === founder.siteId}
          onClick={() => select(siteId)}
        >
          <span>{name}</span>
          {siteId !== founder.siteId && <SiteStatus siteId={siteId} />}
          <small>{siteId === founder.siteId ? "편집 중" : "열기 ↗"}</small>
        </button>
      ))}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (name.trim()) void select();
        }}
      >
        <input
          aria-label="새 사이트 이름"
          value={name}
          maxLength={20}
          placeholder="새 사이트 이름"
          onChange={(event) => {
            key.current = "";
            setName(event.target.value);
          }}
          disabled={busy}
        />
        <button
          className="g-btn g-btn--primary"
          disabled={!name.trim() || /[<>]/.test(name) || busy}
        >
          사이트 추가
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

// 구형 초안의 비교 기준은 주소에 묶여 있다. 주소와 함께 ID를 처음 바꾸면
// 서버가 기준을 찾을 수 없으므로, 먼저 예전 내용과 주소 그대로 ID만 저장한다.
function identifyBeforeMove(before: ExtraPage[], next: ExtraPage[]) {
  if (before.length !== next.length) return;
  const index = before.findIndex((old, i) =>
    !old.pageId && next[i].pageId && old.path !== next[i].path &&
    !next.some((p) => p.path === old.path) &&
    !before.some((p) => p.pageId === next[i].pageId));
  if (index < 0) return;
  return before.map((page, i) => i === index
    ? { ...page, pageId: next[i].pageId, kind: next[i].kind }
    : page);
}

const pageConflict = "다른 창에서 페이지를 변경했어요. 현재 편집 내용을 따로 보관하고 새로고침해 주세요.";

// 서버가 객체의 키 순서를 바꿀 수 있다. 페이지와 섹션의 순서, 모든 필드의 값은 같아야 한다.
function pageContent(pages: ExtraPage[]) {
  return JSON.stringify(pages, (_, value) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.keys(value).sort().map((key) => [key, value[key]]))
      : value,
  );
}

export function usePages(
  site: string,
  page: number,
  busy: boolean,
  say: (message: string) => void,
) {
  const [pages, setPages] = useState<ExtraPage[]>([]);
  // 읽는 쪽 배포가 끝났다고 서버가 알린 뒤에만 새 필드를 작성한다.
  const [linksEnabled, enableLinks] = useState(false);
  const [changed, mark] = useState(false);
  const [error, fail] = useState("");
  const [loaded, ready] = useState(false);
  const [writing, setWriting] = useState(false);
  const [moving, setMoving] = useState(false);
  const identifying = useRef(false);
  const interrupted = useRef<ExtraPage[] | undefined>(undefined);
  const confirmed = useRef<ExtraPage[]>([]);
  const version = useRef(0);
  const queue = useRef(Promise.resolve(true));
  // 닫기 직전 blur로 시작한 저장도 즉시 확인한다. changed는 공개본과의 차이다.
  const unsavedSite = useRef("");
  const unconfirmed = useRef<ExtraPage[] | undefined>(undefined);
  const read = (domainPublishing || localPageLinks) && !!site && site !== "b";
  const editable = read && (domainPublishing || linksEnabled);
  const enabled = read && (editable || pages.length > 0);
  const readOnly = !editable || !loaded || moving;
  useEffect(() => {
    if (!read) return;
    let stopped = false;
    sitePages(site)
      .then((result) => {
        if (stopped) return;
        version.current = result.version;
        confirmed.current = result.pages;
        setPages(result.pages);
        enableLinks(result.linksEnabled === true);
        mark(result.changed);
        ready(true);
      })
      .catch(() => {
        if (!stopped)
          fail("페이지 목록을 불러오지 못했어요. 새로고침해 주세요.");
      });
    return () => {
      stopped = true;
    };
  }, [read, site]);
  function save(next: ExtraPage[]) {
    if (readOnly || identifying.current || (interrupted.current && interrupted.current !== next)) return;
    const prepare = identifyBeforeMove(confirmed.current, next);
    if (prepare) {
      identifying.current = true;
      setMoving(true);
    }
    unsavedSite.current = site;
    setPages(next);
    mark(true);
    setWriting(true);
    const changedInAnotherTab = new Error(pageConflict);
    async function send(batch: ExtraPage[]) {
      const recovering = batch === unconfirmed.current;
      unconfirmed.current = batch;
      let result;
      try {
        result = await sitePages(site, batch, version.current);
      } catch (error) {
        if (!recovering || statusOf(error) !== 409 || !stockPhotoIssue(error)) throw error;
        // 저장 뒤 승인 해제로 재전송이 거절되면 내 저장 한 건만 확인하고 버전을 이어간다.
        result = await sitePages(site);
        if (result.version !== version.current &&
            (result.version !== version.current + 1 || pageContent(result.pages) !== pageContent(batch))) {
          unconfirmed.current = undefined;
          throw changedInAnotherTab;
        }
        version.current = result.version;
        confirmed.current = result.pages;
        if (batch === next) throw error;
      }
      unconfirmed.current = undefined;
      version.current = result.version;
      confirmed.current = result.pages;
      return result;
    }
    const pending = queue.current.then(async () => {
      try {
        // A lost response may hide a successful write. Replay exactly that
        // batch before applying a later edit, preserving the cross-tab check.
        const replay = unconfirmed.current && unconfirmed.current !== next
          ? await send(unconfirmed.current) : undefined;
        const first = prepare && identifyBeforeMove(confirmed.current, next);
        if (prepare) {
          const assigned = first ? await send(first) : replay;
          if (!assigned?.linksEnabled || !prepare.every((p, i) =>
            assigned.pages[i]?.path === p.path && assigned.pages[i]?.pageId === p.pageId)) {
            interrupted.current = next;
            fail("페이지 ID를 확인하지 못했어요. 새로고침 후 주소를 바꿔 주세요.");
            return false;
          }
        }
        const result = await send(next);
        interrupted.current = undefined;
        if (pending === queue.current) {
          unsavedSite.current = "";
          fail("");
          enableLinks(result.linksEnabled === true);
          mark(result.changed);
        }
        return true;
      } catch (error) {
        if (prepare) interrupted.current = next;
        const status = statusOf(error);
        if (status && status >= 400 && status < 500 && status !== 408) unconfirmed.current = undefined;
        if (detailOf(error) === "PAGE_LINKS_NOT_ENABLED") {
          enableLinks(false);
          fail(PAGE_LINKS_PAUSED);
          return false;
        }
        const photo = stockPhotoIssue(error);
        if (photo) {
          fail("페이지를 저장하지 못했어요. " + photo);
          return false;
        }
        const image = siteImageIssue(error);
        if (image) {
          fail("추가 페이지를 저장하지 못했어요. " + image);
          return false;
        }
        if (error === changedInAnotherTab || detailOf(error) === "PAGES_CHANGED") {
          fail(pageConflict);
          return false;
        }
        fail("페이지를 저장하지 못했어요. 내용을 확인하고 다시 저장해 주세요.");
        return false;
      } finally {
        if (prepare) {
          identifying.current = false;
          setMoving(false);
        }
        if (pending === queue.current) setWriting(false);
      }
    });
    queue.current = pending;
  }
  const active = pages[page - 1];
  const editor = useEditor({
    draft: active && { spec: active.spec, jobId: active.pageId ?? active.path, revision: 1 },
    setDraft: (next) => {
      if (
        !active ||
        !next ||
        typeof next === "function" ||
        next.jobId !== (active.pageId ?? active.path)
      )
        return;
      save(
        pages.map((item) =>
          item === active ? { ...item, spec: next.spec } : item,
        ),
      );
    },
    busy,
    say,
    onAsk: () =>
      say("추가 페이지에서는 글 고치기 도구로 내용을 수정해 주세요."),
  });
  return {
    enabled,
    readOnly: readOnly || !!interrupted.current,
    linksEnabled,
    pages,
    active,
    save,
    editor,
    changed,
    error,
    writing,
    fieldsForPublish(slug?: string, hasLinks = false) {
      const local = localPageLinks && editable && (pages.length > 0 || changed || hasLinks);
      if (!slug && !local) return {};
      return { ...(slug ? { slug } : {}), pages, pagesVersion: version.current };
    },
    get version() { return version.current; },
    hasUnsavedPages: () => read && unsavedSite.current === site,
    saved: () => queue.current,
    async published() {
      if (!read || !(await queue.current)) return;
      const saved = queue.current;
      setWriting(true);
      try {
        const result = await sitePages(site);
        if (saved !== queue.current) return;
        version.current = result.version;
        // 게시 시 서버가 홈의 테마와 머리말·꼬리말을 합친다. 예전 편집
        // 기록으로 공통 디자인을 되돌리지 않게 새 원본과 함께 갱신한다.
        confirmed.current = result.pages;
        editor.reset();
        setPages(result.pages);
        enableLinks(result.linksEnabled === true);
        mark(result.changed);
        fail("");
      } catch {
        ready(false);
        fail("공개 후 페이지 목록을 확인하지 못했어요. 새로고침해 주세요.");
      } finally {
        setWriting(false);
      }
    },
    ready: !read || (loaded && !writing && !error),
  };
}

export function AddPage({
  spec,
  pages,
  linksEnabled = false,
  onAdd,
  disabled,
}: {
  spec: Spec;
  pages: ExtraPage[];
  linksEnabled?: boolean;
  onAdd: (page: ExtraPage) => void;
  disabled: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [title, setTitle] = useState("");
  const [path, setPath] = useState("");
  const [kind, setKind] = useState<PageKind>("article");
  const invalid = /[<>]/.test(title) || !validPagePath(path);
  if (pages.length >= 12) return <span>추가 페이지는 12개까지 만들 수 있어요.</span>;
  const taken = pages.some((page) => page.path === path);
  const duplicate = linksEnabled && kind === "detail" && pages.some((page) => page.kind === "detail");
  return (
    <>
      <button
        type="button"
        className="add-page"
        disabled={disabled}
        onClick={() => dialog.current?.showModal()}
      >
        ＋ 페이지
      </button>
      <dialog className="site-rename" ref={dialog} aria-label="페이지 추가">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (!title.trim() || invalid || taken || duplicate || disabled) return;
            const copy = { ...spec };
            delete copy.links;
            onAdd({ title: title.trim(), path, spec: copy, ...(linksEnabled ? { pageId: newPageId(), kind } : {}) });
            dialog.current?.close();
            setTitle("");
            setPath("");
            setKind("article");
          }}
        >
          <label>
            페이지 이름
            <input
              autoFocus
              maxLength={80}
              value={title}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <label>
            주소 경로
            <input
              placeholder="about"
              maxLength={63}
              value={path}
              onChange={(event) => setPath(event.target.value.toLowerCase())}
            />
          </label>
          {linksEnabled && <PageKindField value={kind} onChange={setKind} />}
          <p>
            {duplicate
              ? "상세 페이지는 한 개만 만들 수 있어요. 기존 상세 페이지를 사용해 주세요."
              : path && invalid
              ? "영문 소문자, 숫자, 중간 하이픈으로 다른 경로를 입력하세요."
              : taken
                ? "이미 사용 중인 경로입니다."
                : linksEnabled
                  ? "메인 페이지의 글과 배치를 복사해요. 이동 버튼은 페이지 설정에서 따로 연결해 주세요."
                  : "메인 페이지를 복사해 새 페이지를 만들어요. 각 페이지의 글과 배치를 따로 편집할 수 있어요."}
          </p>
          <footer>
            <button type="button" onClick={() => dialog.current?.close()}>
              취소
            </button>
            <button
              type="submit"
              disabled={disabled || invalid || taken || duplicate || !title.trim()}
            >
              추가
            </button>
          </footer>
        </form>
      </dialog>
    </>
  );
}
