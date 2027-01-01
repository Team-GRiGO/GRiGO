import { type ReactNode, useContext, useEffect, useMemo, useState } from "react";
import { type Block, SectionPhotos } from "@grigo/renderer";
import { type EditorImage, editorImages, editorPhoto } from "./api";
import styles from "./appearance.module.css";

// 같은 사이트의 편집기, 시안, 목록은 요청 중인 사진과 완성된 주소를 함께 쓴다.
// 개인 사진은 이 화면을 닫거나 사이트를 전환하면 메모리에서 해제한다.
function photoCache(site: string) {
  const items = new Map<string, string | Promise<string>>();
  let controller = new AbortController();
  function load(id: string) {
    const existing = items.get(id);
    if (existing) return existing;
    const { signal } = controller;
    const pending = editorPhoto(site, id, signal).then((blob) => {
      signal.throwIfAborted();
      const src = URL.createObjectURL(blob);
      items.set(id, src);
      return src;
    }).catch((error) => {
      if (!signal.aborted) items.delete(id);
      throw error;
    });
    items.set(id, pending);
    return pending;
  }
  function clear() {
    controller.abort();
    controller = new AbortController();
    for (const item of items.values()) if (typeof item === "string") URL.revokeObjectURL(item);
    items.clear();
  }
  return { load, clear };
}

export function StudioPhotos({ site, children }: { site: string; children: ReactNode }) {
  const cache = useMemo(() => photoCache(site), [site]);
  useEffect(() => cache.clear, [cache]);
  return <SectionPhotos.Provider value={cache.load}>{children}</SectionPhotos.Provider>;
}

const labels = {
  image: "사진", images: "사진", backgroundImage: "배경 사진", photo: "사진",
  avatar: "프로필 사진", avatars: "프로필 사진", logo: "로고",
};
type Slot = {
  path: string[];
  label: string;
  value: string;
  hero: boolean;
  personal: boolean;
};

// 서버의 section_edits와 같은 범위에서 기존 사진 자리만 찾는다.
export function photoSlots(block: Block) {
  const slots: Slot[] = [];
  const hidden = (block as Block & { hidden?: string[] }).hidden ?? [];
  function visit(value: unknown, path: string[], key: string) {
    if (hidden.includes(path.join("."))) return;
    if (Array.isArray(value)) {
      value.forEach((item, i) => visit(item, [...path, String(i)], key));
    } else if (value && typeof value === "object") {
      for (const [child, item] of Object.entries(value))
        visit(item, [...path, child], child);
    } else if (Object.hasOwn(labels, key) && typeof value === "string" &&
      /^asset_[a-zA-Z0-9_-]+$/.test(value)) {
      slots.push({
        label: labels[key as keyof typeof labels],
        path, value,
        hero: /^(Hero|SlideHero)/.test(block.type) || key === "backgroundImage",
        personal: ["LogoMarquee", "CaseCards"].includes(block.type) ||
          path.some((p) => ["logo", "avatar", "avatars", "instructor"].includes(p)),
      });
    }
  }
  visit(block.props, [], "");
  return slots;
}

export function canPick(slot: Slot, image: EditorImage) {
  return image.source === "upload" || (!slot.personal && (!slot.hero || image.hero));
}
export function replacePhoto(block: Block, slot: Slot, image: EditorImage) {
  if (!canPick(slot, image)) return block;
  const props = structuredClone(block.props!);
  const parent = slot.path.slice(0, -1).reduce(
    (node, key) => node[key] as Record<string, unknown>, props,
  );
  parent[slot.path.at(-1)!] = image.id;
  return { ...block, props };
}

function Choice({ image, active, pick }: {
  image: EditorImage;
  active: boolean;
  pick: () => void;
}) {
  const [src, show] = useState<string>();
  const [state, mark] = useState<"loading" | "ready" | "error">("loading");
  const photos = useContext(SectionPhotos);
  useEffect(() => {
    if (image.source === "stock") {
      show("/sections/photos/" + image.id.slice(6) + ".webp");
      return;
    }
    if (!photos) return mark("error");
    let active = true;
    Promise.resolve(photos(image.id)).then((url) => {
      if (active) show(url);
    }).catch(() => { if (active) mark("error"); });
    return () => { active = false; };
  }, [photos, image.id, image.source]);
  return (
    <button type="button" className={styles.choice} aria-pressed={active}
      disabled={state !== "ready"} onClick={pick} title={image.label}>
      {src && state !== "error" &&
        <img alt="" src={src} onLoad={() => mark("ready")} onError={() => mark("error")} />}
      <span>{state === "error" ? "사진을 열 수 없어요" : image.label}</span>
    </button>
  );
}

const size = 6;
export function Photos({ site, block, change }: {
  site: string;
  block: Block;
  change: (next: Block) => void;
}) {
  const slots = photoSlots(block);
  const [slotIndex, select] = useState(0);
  const [images, set] = useState<EditorImage[]>();
  const [error, failed] = useState(false);
  const [attempt, retry] = useState(0);
  const [offset, move] = useState(0);
  const slot = slots[slotIndex];
  useEffect(() => {
    if (!slots.length) return;
    const abort = new AbortController();
    failed(false);
    editorImages(site, abort.signal).then((list) => {
      if (!abort.signal.aborted) set(list);
    }).catch(() => { if (!abort.signal.aborted) failed(true); });
    return () => abort.abort();
  }, [site, slots.length, attempt]);
  if (!slot) return <p>이 섹션에는 바꿀 사진이 없어요.</p>;
  const choices = images?.filter((image) => canPick(slot, image));
  return (
    <>
      <label htmlFor="photo-slot">바꿀 사진</label>
      <select id="photo-slot" value={slotIndex}
        onChange={(event) => { select(Number(event.target.value)); move(0); }}>
        {slots.map(({ label, value }, i) =>
          <option key={i} value={i}>
            {i + 1}. {label} · {images?.find((image) => image.id === value)?.label ?? "기본 사진"}
          </option>)}
      </select>
      {error ? <p role="alert">목록을 불러오지 못했어요.{" "}
        <button type="button" className="g-btn" onClick={() => retry(attempt + 1)}>다시 시도</button>
      </p> : !choices ? <p role="status">사진을 불러오고 있어요.</p> :
        !choices.length ? <p>선택할 사진이 없어요. 이 사이트에 사진을 올린 뒤 다시 열어 주세요.</p> :
        <>
          <p>{slot.personal ? "이 사이트에 올린 사진만 쓸 수 있어요." :
            "이 사이트에 올린 사진과 승인된 공용 사진에서 골라 주세요."}</p>
          <div className={styles.gallery}>
            {choices.slice(offset, offset + size).map((image) =>
              <Choice key={image.id} image={image} active={slot.value === image.id}
                pick={() => change(replacePhoto(block, slot, image))} />)}
          </div>
          {choices.length > size &&
            <div className={styles.row}>
              <button type="button" className="g-btn" disabled={!offset}
                onClick={() => move(offset - size)}>이전</button>
              <span>{1 + offset / size} / {Math.ceil(choices.length / size)}</span>
              <button type="button" className="g-btn" disabled={offset + size >= choices.length}
                onClick={() => move(offset + size)}>다음</button>
            </div>}
        </>}
    </>
  );
}
