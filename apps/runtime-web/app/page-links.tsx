import type { LinkTarget, PageKind, Spec } from "@grigo/renderer";
import styles from "./page-links.module.css";

type Item = { id: string; name: string; price: number; image?: string };
type PublicPage = { pageId?: string; path: string; title: string; kind?: PageKind; spec?: Spec };
export type PublicRoutes = {
  siteId: string;
  spec: Spec;
  pages?: PublicPage[];
  items?: Item[];
  item?: Item;
  formVersion?: string;
  current?: string;
};

const validPath = (path: string) => typeof path === "string" &&
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(path) && !path.startsWith("xn--");
const validId = (id: string) => typeof id === "string" && /^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/.test(id);

// 공개 당시에 함께 저장한 경로, 본문, 항목만 읽는다.
export function readPage<T extends PublicRoutes>(site: T, path: string, itemId: string | null) {
  // 200 응답에 본문이 없으면 주소 오류가 아니다. 호출자가 다시 시도할 수 있게 한다.
  if (!site?.spec || !Array.isArray(site.spec.blocks)) throw Error("Invalid home response");
  if (!path) return site;
  if (!validPath(path)) return;
  const page = site.pages?.find((p) => p.path === path);
  if (!page) return;
  if (!page.spec || !Array.isArray(page.spec.blocks)) throw Error("Invalid page response");
  const item = page.kind === "detail" && itemId && validId(itemId)
    ? site.items?.find((entry) => entry.id === itemId)
    : undefined;
  if (page.kind === "detail" && !item) return;
  return { ...site, spec: page.spec, current: page.path, item, formVersion: undefined };
}

function address(siteId: string, path: string, published: boolean, item?: string, feature?: string) {
  const query = new URLSearchParams();
  if (!published) {
    query.set("site", siteId);
    if (path) query.set("page", path);
  }
  if (item) query.set("item", item);
  if (feature) query.set("feature", feature);
  return "/" + (published ? encodeURIComponent(path) : "") + (query.size ? "?" + query : "");
}

export function buttonHref(site: PublicRoutes, target: LinkTarget, published: boolean) {
  if (target.kind === "feature")
    return address(site.siteId, "", published, undefined, target.feature);
  if (target.kind === "section") return;
  if (target.kind === "page" && target.pageId === "home") return address(site.siteId, "", published);
  if (!validId(target.pageId)) return;
  const page = site.pages?.find((p) => p.pageId === target.pageId);
  if (!page || !validPath(page.path)) return;
  if (target.kind === "item") {
    if (page.kind !== "detail" || !validId(target.itemId) ||
        !site.items?.some((item) => item.id === target.itemId)) return;
    return address(site.siteId, page.path, published, target.itemId);
  }
  if (page.kind !== "detail") return address(site.siteId, page.path, published);
}

function imagePath(asset?: string) {
  if (!asset || !/^asset_[A-Za-z0-9_-]{1,96}$/.test(asset)) return;
  const name = asset.slice(6);
  if (name.startsWith("upload_")) return;
  return name.startsWith("stock_")
    ? "/sections/photos/" + name + ".webp"
    : "/sections/assets/" + name + ".svg";
}

function jump(doc: Document | undefined, id: string) {
  const block = [...(doc ?? document).querySelectorAll<HTMLElement>("[data-block]")]
    .find((node) => node.dataset.block === id);
  if (!block) return;
  block.tabIndex = -1;
  block.focus({ preventScroll: true });
  block.scrollIntoView({ block: "start" });
}

export function PageMenu({ site, published, drawn, feature }: {
  site?: PublicRoutes;
  published: boolean;
  drawn?: Document;
  feature: (name: "apply" | "booking") => void;
}) {
  if (!site || (!site.pages?.length && !site.spec.links?.length && !site.item)) return null;
  const image = imagePath(site.item?.image);
  return (
    <div className={styles.routes}>
      {!!site.pages?.length && <nav className="public-pages" aria-label="페이지 이동">
        <a href={address(site.siteId, "", published)} aria-current={!site.current ? "page" : undefined}>홈</a>
        {site.pages.map(({ pageId, path, title, kind }) => kind !== "detail" && validPath(path) && (
          <a key={pageId ?? path} href={address(site.siteId, path, published)}
            aria-current={site.current === path ? "page" : undefined}>{title}</a>
        ))}
      </nav>}
      {site.item && <section className={styles.item} aria-label="상품·서비스 정보">
        {image && <img src={image} alt="" />}
        <h2>{site.item.name}</h2>
        <strong>{site.item.price.toLocaleString("ko-KR")}원</strong>
      </section>}
      {!!site.spec.links?.length &&
        <nav className={styles.buttons} aria-label="바로가기">
          {site.spec.links.map(({ id, label, target }) => {
            if (target.kind === "section")
              return <button type="button" key={id} onClick={() => jump(drawn, target.sectionId)}>{label}</button>;
            if (target.kind === "feature" && !site.current)
              return <button type="button" key={id} onClick={() => feature(target.feature)}>{label}</button>;
            const href = buttonHref(site, target, published);
            return href ? <a key={id} href={href}>{label}</a> : null;
          })}
        </nav>}
    </div>
  );
}
