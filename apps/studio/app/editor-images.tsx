import { type ReactNode, useContext, useEffect, useMemo, useRef, useState } from "react";
import { type Block, SectionPhotos } from "@grigo/renderer";
import {
  type EditorImage, editorImages, editorPhoto, siteImageIssue, statusOf,
  uploadEditorImage, uploadsEnabled,
} from "./api";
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

const uploadErrors: Record<number, string> = {
  401: "로그인한 뒤 다시 시도해 주세요.",
  403: "이 사이트에 사진을 올릴 수 없어요. 로그인한 계정을 확인해 주세요.",
  413: "5 MB 이하, 2,500만 화소 이하의 사진을 골라 주세요.",
  415: "열 수 있는 JPG, PNG 또는 WebP 사진을 골라 주세요.",
  422: "빈 파일이거나 파일 이름이 올바르지 않아요. 파일과 이름을 확인해 주세요.",
  429: "지금은 사진을 많이 올리고 있어요. 잠시 후 다시 시도해 주세요.",
};
type PendingPhoto = { file: File; key: string };

function UploadPhoto({ site, uploaded }: { site: string; uploaded: (id: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const request = useRef<AbortController | undefined>(undefined);
  const [busy, sending] = useState(false);
  const [error, fail] = useState("");
  const [retry, remember] = useState<PendingPhoto>();
  useEffect(() => () => request.current?.abort(), []);
  async function send(photo: PendingPhoto) {
    if (request.current) return;
    const abort = new AbortController();
    request.current = abort;
    sending(true);
    remember(undefined);
    fail("");
    try {
      const id = await uploadEditorImage(site, photo.file, photo.key, abort.signal);
      if (!abort.signal.aborted) uploaded(id);
    } catch (error) {
      if (abort.signal.aborted) return;
      const status = statusOf(error);
      if (!status || status >= 500 || status === 429 || status === 408) remember(photo);
      fail(siteImageIssue(error) ?? uploadErrors[status ?? 0] ??
        "사진을 올렸는지 확인하지 못했어요. 목록을 다시 불러오거나 같은 사진으로 다시 시도해 주세요.");
    } finally {
      request.current = undefined;
      if (!abort.signal.aborted) sending(false);
    }
  }
  return <div className={styles.upload}>
    <input type="file" ref={input} aria-label="올릴 사진" hidden
      accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
      disabled={busy} onChange={(event) => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = "";
        if (file) void send({ file, key: crypto.randomUUID() });
      }} />
    <button type="button" className="g-btn g-btn--md" disabled={busy}
      aria-describedby="photo-upload-hint" onClick={() => input.current?.click()}>
      {busy ? "사진 올리는 중…" : "사진 올리기"}
    </button>
    <p id="photo-upload-hint">JPG·PNG·WebP 한 장, 최대 5 MB. 사진은 선택 즉시 이 사이트에 저장돼요. 페이지에 적용하고 공개해야 방문자가 볼 수 있어요.</p>
    {error && <p role="alert">{error}</p>}
    {retry && <button type="button" className="g-btn" onClick={() => void send(retry)}>같은 사진 다시 올리기</button>}
  </div>;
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
  const [lastUpload, remember] = useState<string>();
  const [offset, move] = useState(0);
  const slot = slots[slotIndex];
  useEffect(() => {
    if (!slots.length) return;
    const abort = new AbortController();
    failed(false);
    set(undefined);
    move(0);
    editorImages(site, abort.signal).then((list) => {
      if (abort.signal.aborted) return;
      // 방금 올린 사진부터 보여주되 적용은 사용자가 직접 고른 뒤에만 한다.
      const recent = list.find((image) => image.id === lastUpload);
      set(recent ? [recent, ...list.filter((image) => image !== recent)] : list);
    }).catch(() => { if (!abort.signal.aborted) failed(true); });
    return () => abort.abort();
  }, [site, slots.length, attempt, lastUpload]);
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
      {uploadsEnabled(site) && <UploadPhoto key={site} site={site} uploaded={remember} />}
      {error ? <p role="alert">목록을 불러오지 못했어요.{" "}
        <button type="button" className="g-btn" onClick={() => retry(attempt + 1)}>다시 시도</button>
      </p> : !choices ? <p role="status">사진을 불러오고 있어요.</p> :
        !choices.length ? <p>{uploadsEnabled(site) ? "아직 고를 사진이 없어요. ‘사진 올리기’로 추가해 주세요." :
          "지금은 선택할 사진이 없어요."}</p> :
        <>
          <p role="status">{lastUpload && slot.value === lastUpload
            ? "올린 사진을 골랐어요. 미리 본 뒤 ‘적용’을 눌러 주세요."
            : lastUpload && choices.some((image) => image.id === lastUpload)
              ? "사진을 올렸어요. 아래에서 바꿀 사진을 골라 주세요."
            : slot.personal ? "이 사이트에 올린 사진만 쓸 수 있어요." :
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
      {!error && images && uploadsEnabled(site) && <button type="button" className={styles.reload}
        onClick={() => retry(attempt + 1)}>사진 목록 다시 불러오기</button>}
    </>
  );
}
