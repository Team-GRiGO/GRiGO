import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { textOf, type LinkTarget, type PageKind, type SiteLink, type Spec } from "@grigo/renderer";
import { validSlug, type ExtraPage } from "./api";
import { sharedFrame } from "./shared-frame";
import styles from "./page-links.module.css";

const kinds: Record<PageKind, string> = {
  article: "글", list: "목록", detail: "상세", feature: "기능",
};
const idPattern = /^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/;
const random = () => crypto.randomUUID().replaceAll("-", "");
export const newPageId = () => "p_" + random();
export const validPagePath = (path: string) => validSlug(path) &&
  !["assets", "sections", "api", "static", "sites", "v1", "auth"].includes(path);

export function PageKindField({ value, onChange }: {
  value: PageKind;
  onChange: (value: PageKind) => void;
}) {
  return (
    <label className={styles.kind}>
      페이지 종류
      <select value={value} onChange={(e) => onChange(e.target.value as PageKind)}>
        {Object.entries(kinds).map(([id, title]) =>
          <option key={id} value={id}>{title}</option>)}
      </select>
    </label>
  );
}

export function missingTarget(spec: Spec, pages: ExtraPage[]) {
  for (const { target, label } of spec.links ?? []) {
    if (target.kind === "section") {
      if (!spec.blocks.some((b) => b.id === target.sectionId)) return label;
    } else if (target.kind === "page" || target.kind === "item") {
      if (target.kind === "page" && target.pageId === "home") continue;
      const destination = pages.find((p) => p.pageId === target.pageId);
      if (!destination || (target.kind === "page" && destination.kind === "detail") || (target.kind === "item" &&
        (destination.kind !== "detail" || !idPattern.test(target.itemId)))) return label;
    }
  }
}

export function linkWarning(home: Spec, pages: ExtraPage[]) {
  for (const page of [{ title: "메인 페이지", path: "", spec: home }, ...pages]) {
    const name = missingTarget(sharedFrame(home, page), pages);
    if (name) return page.title + "의 ‘" + name + "’ 버튼이 갈 곳을 페이지 설정에서 다시 골라 주세요.";
  }
  return "";
}

function Destination({ spec, pages, target, change }: {
  spec: Spec;
  pages: ExtraPage[];
  target: LinkTarget;
  change: (target: LinkTarget) => void;
}) {
  const available = pages.filter((p) => target.kind === "item" ? p.kind === "detail" : p.kind !== "detail");
  return <>
    <label>이동할 곳
      <select value={target.kind === "feature" ? target.feature : target.kind}
        onChange={(e) => {
          switch (e.target.value) {
            case "section": return change({ kind: "section", sectionId: spec.blocks[0].id });
            case "page": return change({ kind: "page", pageId: "home" });
            case "item": return change({ kind: "item", pageId: "", itemId: "" });
            case "apply": return change({ kind: "feature", feature: "apply" });
            case "booking": return change({ kind: "feature", feature: "booking" });
          }
        }}>
        <option value="page">다른 페이지</option>
        <option value="section" disabled={!spec.blocks.length}>이 페이지 안의 섹션</option>
        <option value="item">상품·서비스 상세</option>
        <option value="apply">홈에서 신청하기</option>
        <option value="booking">홈에서 예약하기</option>
      </select>
    </label>
    {target.kind === "section" &&
      <label>대상 섹션
        <select value={target.sectionId}
          onChange={(e) => change({ kind: "section", sectionId: e.target.value })}>
          {!spec.blocks.some((b) => b.id === target.sectionId) &&
            <option disabled value={target.sectionId}>섹션을 다시 선택하세요</option>}
          {spec.blocks.map((block, i) =>
            <option key={block.id} value={block.id}>{i + 1}. {textOf(block) || "섹션"}</option>)}
        </select>
      </label>}
    {(target.kind === "page" || target.kind === "item") &&
      <label>대상 페이지
        <select required value={target.pageId} onChange={(e) => change({ ...target, pageId: e.target.value })}>
          {target.kind === "page" && <option value="home">메인 페이지</option>}
          {!(target.kind === "page" && target.pageId === "home") &&
            !available.some((page) => page.pageId === target.pageId) &&
            <option value={target.pageId} disabled>페이지를 선택하세요</option>}
          {available.map((page) =>
            <option key={page.pageId} value={page.pageId}>{page.title} (/{page.path})</option>)}
        </select>
      </label>}
    {target.kind === "item" && (available.length ?
      <label>항목 ID
        <input required maxLength={64} value={target.itemId} autoComplete="off"
          onChange={(e) => change({ ...target, itemId: e.target.value.trim() })} />
      </label> : <p>상세 페이지를 먼저 추가해 주세요.</p>)}
    {target.kind === "feature" && <p>홈에 이 기능이 켜져 있어야 공개할 수 있어요.</p>}
  </>;
}

type Options = {
  home: Spec;
  pages: ExtraPage[];
  index: number;
  disabled: boolean;
  save: (pages: ExtraPage[], nextHome?: Spec) => void;
  remove: () => void;
};

function Settings({ home, pages, index, disabled, save, remove, close }: Options & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const active = pages[index];
  const spec = active?.spec ?? home;
  const [title, setTitle] = useState(active?.title ?? "");
  const [path, setPath] = useState(active?.path ?? "");
  const [kind, setKind] = useState(active?.kind ?? "article");
  const [links, setLinks] = useState<SiteLink[]>(spec.links ?? []);
  // 구형 페이지의 ID는 미리보기 동안만 준비하고, 직접 저장하는 페이지와 연결 대상에만 쓴다.
  const [ids] = useState(() => pages.map((p) => p.pageId ?? newPageId()));
  const choices = pages.map((p, i) => ({
    ...p, pageId: ids[i], ...(index === i ? { title, kind, path } : {}),
  }));
  const named = active && (active.path !== path || active.title !== title.trim() ||
    (active.kind ?? "article") !== kind);
  const trimmed = links.map((link) => ({ ...link, label: link.label.trim() }));
  const linked = JSON.stringify(trimmed) !== JSON.stringify(spec.links ?? []);
  const updated = { ...spec };
  if (linked) {
    if (trimmed.length) updated.links = trimmed;
    else delete updated.links;
  }
  const invalid = active && (!title.trim() || /[<>]/.test(title) || !validPagePath(path));
  const taken = active && pages.some((p, i) => i !== index && p.path === path);
  const duplicate = active && kind === "detail" && pages.some((p, i) => i !== index && p.kind === "detail");
  const missing = missingTarget(updated, choices);
  const invalidButton = trimmed.some((link) => /[<>\x00-\x1f\x7f]/.test(link.label));
  const disabledSave = disabled || !(named || linked) || invalid || taken || duplicate || !!missing ||
    invalidButton || trimmed.some((link) => !link.label);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  function patch(id: string, change: Partial<SiteLink>) {
    setLinks(links.map((l) => l.id === id ? { ...l, ...change } : l));
  }
  function submit() {
    if (disabledSave) return;
    const next = pages.map((page, i) => {
      if (i === index) return { ...page, pageId: ids[i], title: title.trim(), path, kind, spec: updated };
      const targeted = trimmed.some(({ target }) => "pageId" in target && target.pageId === ids[i]);
      if (!page.pageId && targeted) return { ...page, pageId: ids[i], kind: page.kind ?? "article" };
      return page;
    });
    save(next, active ? undefined : updated);
    close();
  }
  return createPortal(
    <dialog className={styles.settings} ref={dialog} aria-labelledby="settings-title" onCancel={close}>
      <form onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <h2 id="settings-title">페이지 설정</h2>
        <div className={styles.fields}>
          {active ? <>
            <label>페이지 이름
              <input required maxLength={80} value={title} onChange={(e) => setTitle(e.target.value)} />
            </label>
            <label>주소 경로
              <input required maxLength={63} value={path} autoCapitalize="none"
                onChange={(e) => setPath(e.target.value.toLowerCase())} />
            </label>
            {invalid && <p role="alert">이름을 확인하고 주소에 영문 소문자, 숫자, 중간 하이픈을 써 주세요.</p>}
            {taken && <p role="alert">이미 사용 중인 경로예요.</p>}
            <PageKindField value={kind} onChange={setKind} />
            {duplicate && <p role="alert">상세 페이지 하나를 모든 항목에 함께 써요. 다른 종류를 골라 주세요.</p>}
          </> : <p>메인 페이지에 표시할 이동 버튼을 정해 주세요.</p>}
          <h3>이동 버튼</h3>
          <p>페이지 주소를 바꿔도 선택한 페이지로 연결돼요. 다시 공개하면 방문자에게 보여요.</p>
          {links.map((link, i) => (
            <fieldset key={link.id}>
              <legend>버튼 {i + 1}</legend>
              <label>버튼 이름
                <input required maxLength={60} value={link.label}
                  onChange={(e) => patch(link.id, { label: e.target.value })} />
              </label>
              <Destination spec={spec} pages={choices} target={link.target}
                change={(target) => patch(link.id, { target })} />
              <button type="button" className="g-btn"
                onClick={() => setLinks(links.filter((l) => l.id !== link.id))}>버튼 삭제</button>
            </fieldset>
          ))}
          {!!missing && <p role="alert">‘{missing}’ 버튼의 이동할 곳을 확인해 주세요.</p>}
          {invalidButton && <p role="alert">버튼 이름에 꺾쇠나 제어 문자는 쓸 수 없어요.</p>}
          {links.length < 12 ? <button type="button" className="g-btn g-btn--md"
            onClick={() => setLinks([...links, {
              id: "link_" + random(),
              label: "",
              target: { kind: "page", pageId: active ? "home" :
                choices.find((p) => p.kind !== "detail")?.pageId ?? "home" },
            }])}>＋ 이동 버튼 추가</button> : <p>버튼은 한 페이지에 12개까지 추가할 수 있어요.</p>}
          {active && <button type="button" disabled={disabled} className={styles.remove} onClick={() => {
            if (!window.confirm("이 페이지를 삭제할까요? 다음 공개부터 이 주소로 볼 수 없어요.")) return;
            remove();
            close();
          }}>현재 페이지 삭제</button>}
        </div>
        <footer>
          <button type="button" className="g-btn g-btn--lg" onClick={close}>취소</button>
          <button type="submit" className="g-btn g-btn--primary g-btn--lg" disabled={disabledSave}>저장</button>
        </footer>
      </form>
    </dialog>, document.body,
  );
}

export function PageSettings(props: Options) {
  const [open, show] = useState(false);
  return <>
    <button type="button" className={"add-page " + styles.trigger} disabled={props.disabled}
      onClick={() => show(true)}>페이지 설정</button>
    {open && <Settings {...props} close={() => show(false)} />}
  </>;
}
