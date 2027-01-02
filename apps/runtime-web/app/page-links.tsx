import { isSections, validPagePath, type LinkTarget, type PageKind, type Spec } from "@grigo/renderer";
import { catalogHref, won } from "./catalog";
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
  // 보이는 상품이 있는 동안만 온다. 정적 공개본에는 없다.
  catalog?: boolean;
  homeAcceptsForms?: boolean;
  homeFormTitle?: string;
  collect?: boolean;
  current?: string;
};

const validId = (id: string) => typeof id === "string" && /^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/.test(id);

// 공개 당시에 함께 저장한 경로, 본문, 항목만 읽는다.
export function readPage<T extends PublicRoutes>(site: T, path: string, itemId: string | null) {
  // 200 응답에 본문이 없으면 주소 오류가 아니다. 호출자가 다시 시도할 수 있게 한다.
  if (!site?.spec || !Array.isArray(site.spec.blocks)) throw Error("Invalid home response");
  if (!path) return site;
  if (!validPagePath(path)) return;
  const page = site.pages?.find((p) => p.path === path);
  if (!page) return;
  if (!page.spec || !Array.isArray(page.spec.blocks)) throw Error("Invalid page response");
  const item = page.kind === "detail" && itemId && validId(itemId)
    ? site.items?.find((entry) => entry.id === itemId)
    : undefined;
  if (page.kind === "detail" && !item) return;
  // 신청과 방문 기록은 홈 기준이다. 복제한 블록의 ID도 홈과 같을 수 있다.
  return {
    ...site, spec: page.spec, current: page.path, item, collect: false,
    homeAcceptsForms: !!(site.formVersion && site.spec.form),
    homeFormTitle: site.spec.form?.title, formVersion: undefined,
  };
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
  if (!page || !validPagePath(page.path)) return;
  if (target.kind === "item") {
    if (page.kind !== "detail" || !validId(target.itemId) ||
        !site.items?.some((item) => item.id === target.itemId)) return;
    return address(site.siteId, page.path, published, target.itemId);
  }
  if (page.kind !== "detail") return address(site.siteId, page.path, published);
}

export function homeApplyHref(site: PublicRoutes, published: boolean) {
  return address(site.siteId, "", published, undefined, "apply");
}

// 기존 문구나 폼을 보내는 버튼을 바꾸지 않고 신청 경로만 보충한다.
export function needsApplyLink(site: PublicRoutes, drawn?: Document | null) {
  // 준비 중에 잠깐 보였다 사라지지 않도록 성공·실패가 확정된 뒤에만 판단한다.
  if (drawn === undefined || !isSections(site.spec) ||
    !(site.current ? site.homeAcceptsForms : site.formVersion && site.spec.form)) return false;
  if (site.spec.links?.some(({ target }) => target.kind === "feature" && target.feature === "apply"))
    return false;
  // Published legacy sites have no link editor. Leave their layout intact.
  if (!site.spec.links?.length && !site.pages?.some((p) => p.pageId && validId(p.pageId))) return false;
  return !drawn?.querySelector('a[data-action="open-apply"]:not([inert], [inert] *, [hidden], [hidden] *)');
}

function imagePath(asset: string | undefined, photo?: (asset: string) => string) {
  if (!asset || !/^asset_[A-Za-z0-9_-]{1,96}$/.test(asset)) return;
  const name = asset.slice(6);
  if (name.startsWith("upload_")) return photo?.(asset);
  return name.startsWith("stock_")
    ? "/sections/photos/" + name + ".webp"
    : "/sections/assets/" + name + ".svg";
}

function jump(doc: Document | null | undefined, id: string) {
  const block = [...(doc ?? document).querySelectorAll<HTMLElement>("[data-block]")]
    .find((node) => node.dataset.block === id);
  if (!block) return;
  block.tabIndex = -1;
  block.focus({ preventScroll: true });
  block.scrollIntoView({ block: "start" });
}

export function PageMenu({ site, published, drawn, feature, photo, products }: {
  site?: PublicRoutes;
  published: boolean;
  drawn?: Document | null;
  feature: (name: "apply" | "booking") => void;
  photo?: (asset: string) => string;
  // 상품 화면을 보는 중. 홈의 섹션으로 가는 버튼은 여기서 쓸 수 없다.
  products?: boolean;
}) {
  if (!site) return null;
  const apply = !products && needsApplyLink(site, drawn);
  const links = products ? undefined : site.spec.links;
  const title = (site.current ? site.homeFormTitle : site.spec.form?.title)?.trim() || "양식 열기";
  const shop = products || site.catalog;
  if (!apply && !shop && !site.pages?.length && !links?.length && !site.item) return null;
  const image = imagePath(site.item?.image, photo);
  return (
    <div className={styles.routes}>
      {(shop || !!site.pages?.length) && <nav className="public-pages" aria-label="페이지 이동">
        <a href={address(site.siteId, "", published)} aria-current={!site.current && !products ? "page" : undefined}>홈</a>
        {site.pages?.map(({ pageId, path, title, kind }) => kind !== "detail" && validPagePath(path) && (
          <a key={pageId ?? path} href={address(site.siteId, path, published)}
            aria-current={site.current === path ? "page" : undefined}>{title}</a>
        ))}
        {shop && <a href={catalogHref(site.siteId)} aria-current={products ? "page" : undefined}>상품·서비스</a>}
      </nav>}
      {site.item && <section className={styles.item} aria-label="상품·서비스 정보">
        {image && <img src={image} alt="" />}
        <h2>{site.item.name}</h2>
        <strong>{won(site.item.price)}</strong>
      </section>}
      {(apply || !!links?.length) &&
        <nav className={styles.buttons} aria-label="바로가기">
          {apply && (site.current
            ? <a href={homeApplyHref(site, published)}>{title}</a>
            : <button type="button" aria-haspopup="dialog" onClick={() => feature("apply")}>{title}</button>)}
          {links?.map(({ id, label, target }) => {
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
