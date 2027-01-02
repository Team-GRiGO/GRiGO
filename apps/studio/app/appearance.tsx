import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  backgroundOf, type Block, contentOf, isHex, Sections, type Spec, textOf,
} from "@grigo/renderer";
import { Photos } from "./editor-images";
import { framing } from "./shared-frame";
import styles from "./appearance.module.css";

const presets = [["white", "흰색"], ["gray", "회색"], ["tint", "옅은 대표 색"]] as const;
type Color = `#${string}`;
function ColorField({ name, value, change, background }: {
  name: string;
  value?: string;
  change: (color?: Color) => void;
  background?: { block: Block; preset: (color: Block["background"]) => void };
}) {
  const [typing, type] = useState<string>();
  const current = typing ?? (isHex(value) ? value.toUpperCase() : "");
  const invalid = !!current && !isHex(current);
  const id = background ? "block-color" : "brand-color";
  function pick(raw: string) {
    type(raw.toUpperCase());
    const text = raw.toUpperCase();
    if (isHex(text)) change(text);
    else if (!text) change();
  }
  return (
    <div className={styles.field}>
      <div className={styles.row}>
        <label htmlFor={id}>{name}</label>
        <button type="button" className={styles.reset} aria-label={name + " 기본색 사용"}
          onClick={() => { type(undefined); change(); }}>기본색 사용</button>
      </div>
      {background && <div className={styles.presets}>
        {presets.map(([key, label]) =>
          <button type="button" key={key} className="g-btn"
            aria-pressed={background.block.background === key}
            onClick={() => { type(undefined); background.preset(key); }}>{label}</button>)}
      </div>}
      <div className={styles.colors}>
        <input type="color" aria-label={name + " 고르기"}
          value={isHex(value) ? value : "#1a1a1a"}
          onChange={(e) => pick(e.target.value.toUpperCase())} />
        <input type="text" id={id} value={current} placeholder="#RRGGBB"
          aria-invalid={invalid} aria-describedby={invalid ? id + "-error" : undefined}
          spellCheck={false} autoComplete="off" pattern="#[a-fA-F0-9]{6}"
          onChange={(e) => pick(e.target.value.trim())} />
      </div>
      {invalid && <p id={id + "-error"} role="alert"># 뒤에 0~9와 A~F로 여섯 자리를 입력해 주세요.</p>}
      {!background && <p>기본색을 사용하면 지정한 대표 색을 지우고 테마 색을 써요.</p>}
    </div>
  );
}

export function Appearance({ site, original, sharedPreview, selected, close, apply }: {
  site: string;
  original: Spec;
  sharedPreview?: Spec;
  selected: string;
  close: () => void;
  apply: (spec: Spec) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, set] = useState(original);
  // 공통 영역과 링크는 공개 화면처럼 보여 주고, 저장할 원본에는 본문 수정만 남긴다.
  const visible = useMemo(() => {
    if (!sharedPreview) return draft;
    const body = new Map(draft.blocks.filter((b) => !framing(b)).map((b) => [b.id, b]));
    return { ...sharedPreview, blocks: sharedPreview.blocks.map((b) => body.get(b.id) ?? b) };
  }, [sharedPreview, draft]);
  const editable = sharedPreview ? draft.blocks.filter((b) => !framing(b)) : draft.blocks;
  const [id, select] = useState(() =>
    editable.find((b) => b.id === selected)?.id ??
    editable.find((b) => !b.type.startsWith("SiteHeader"))?.id ??
    editable[0].id);
  const block = editable.find((b) => b.id === id)!;
  const changed = contentOf(draft) !== contentOf(original);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  function brand(value?: Color) {
    const next = { ...draft };
    if (value) next.brandColor = value;
    else delete next.brandColor;
    set(next);
  }
  function replace(next: Block) {
    set({ ...draft, blocks: draft.blocks.map((b) => b.id === id ? next : b) });
  }
  function background(value?: Block["background"]) {
    const next = { ...block };
    if (value) next.background = value;
    else delete next.background;
    replace(next);
  }
  return createPortal(
    <dialog className={styles.panel} ref={dialog} aria-labelledby="appearance-title"
      onCancel={(event) => {
        // 파일 선택 창에서 올라온 취소는 적용 전 시안을 유지한다.
        if (event.target === event.currentTarget) close();
      }}>
      <form onSubmit={(event) => {
        event.preventDefault();
        if (!event.currentTarget.checkValidity() || !changed) return;
        apply(draft);
        close();
      }}>
        <header>
          <h2 id="appearance-title">색과 사진 바꾸기</h2>
          <p>미리 보고 적용하면 초안에 저장돼요.</p>
        </header>
        <div className={styles.body}>
          <div className={styles.preview}>
            <Sections spec={visible} full focusBlock={id} />
          </div>
          <div className={styles.controls}>
            {sharedPreview
              ? <p>대표 색과 상단 메뉴, 하단 정보는 메인 페이지에서 바꿔 주세요.</p>
              : <ColorField name="대표 색" value={draft.brandColor} change={brand} />}
            <hr />
            <label htmlFor="appearance-block">편집할 섹션</label>
            <select id="appearance-block" value={id} onChange={(e) => {
              if (e.target.form?.reportValidity()) select(e.target.value);
            }}>
              {visible.blocks.map((b, i) => sharedPreview && framing(b) ? null : (
                <option key={b.id} value={b.id}>{i + 1}. {textOf(b)?.slice(0, 28) ||
                  (b.type.startsWith("SiteHeader") ? "상단 메뉴" :
                    b.type.startsWith("SiteFooter") ? "하단 정보" : "섹션 " + (i + 1))}</option>
              ))}
            </select>
            <ColorField key={id} name="섹션 배경" change={background}
              value={backgroundOf(block.background, visible.brandColor)}
              background={{ block, preset: background }} />
            <hr />
            <Photos key={"images:" + id} block={block} site={site} change={replace} />
          </div>
        </div>
        <footer>
          <button type="button" className="g-btn g-btn--lg" onClick={close}>취소</button>
          <button type="submit" className="g-btn g-btn--lg g-btn--primary" disabled={!changed}>적용</button>
        </footer>
      </form>
    </dialog>, document.body,
  );
}
