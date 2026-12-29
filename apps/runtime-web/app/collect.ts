import { useEffect } from "react";

// 같은 사람을 하루에 한 번만 세려고 쓰는 임의의 번호와 날짜. 다음 날에는 새 번호로 바꿔 날짜끼리 이어지지 않게 한다.
// 사이트마다 따로 둬서 다른 사이트의 방문과도 이어지지 않는다. 사이트 주인이면 번호 대신 "owner"를 둔다.
const keyOf = (site: string) => "grigo-visit-" + site;
const OWNER = "owner";

// 제작 화면의 ‘사이트 보기’로 연 창업자는 방문자가 아니다. 이 브라우저에서는 앞으로도 세지 않는다.
// 창업자가 주소를 복사해 보내도 받은 사람은 방문자로 세도록 표시를 주소에서 지운다.
export function markOwner(site: string) {
  const url = new URL(location.href);
  if (!url.searchParams.has(OWNER)) return;
  url.searchParams.delete(OWNER);
  history.replaceState(null, "", url);
  try {
    localStorage.setItem(keyOf(site), OWNER);
  } catch {
    // 저장할 수 없는 브라우저에서는 누구도 세지 않는다.
  }
}

// 오늘 쓸 방문자 번호. 세지 않을 사람이면 undefined다.
function visitorOf(site: string) {
  try {
    const saved = localStorage.getItem(keyOf(site));
    if (saved === OWNER) return;
    const today = new Date().toLocaleDateString("sv-SE", {
        timeZone: "Asia/Seoul",
      }),
      [day, id] = saved?.split(" ") ?? [];
    if (day === today && id) return id;
    const next = crypto.randomUUID();
    localStorage.setItem(keyOf(site), today + " " + next);
    return next;
  } catch {
    // 저장할 수 없는 브라우저에서는 같은 사람을 알 수 없으니 세지 않는다.
  }
}

// 화면에 절반 이상 나타났거나, 화면보다 긴 부분이 화면의 절반을 채우면 본 것으로 센다.
const isSeen = (e: IntersectionObserverEntry) =>
  e.isIntersecting &&
  (e.intersectionRatio >= 0.5 ||
    e.intersectionRect.height >= (e.rootBounds?.height ?? Infinity) / 2);

// 페이지를 한 번 여는 동안의 기록을 보낸다. 보내지 못해도 페이지에는 영향을 주지 않는다.
function watch(
  api: string,
  site: string,
  releaseId: string,
  page: Document,
) {
  const sent = new Set<string>();
  let visitorId: string | undefined;
  function send(type: "visit" | "seen" | "click", blockId?: string) {
    const now = visitorOf(site);
    if (!now) return;
    // 열어 둔 채 날짜가 바뀌면 새 번호로 새날의 방문부터 다시 센다.
    if (visitorId !== now) {
      visitorId = now;
      sent.clear();
      eye.disconnect(); // 다시 지켜봐야 지금 보이는 부분도 새날의 기록으로 온다.
      send("visit");
      page.querySelectorAll("[data-block]").forEach((e) => eye.observe(e));
    }
    const what = type + ":" + (blockId ?? "");
    if (sent.has(what)) return;
    sent.add(what);
    fetch(api + "/sites/" + site + "/events", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // 버튼을 눌러 다른 페이지로 가도 끝까지 보낸다.
      keepalive: true,
      body: JSON.stringify({
        eventId: crypto.randomUUID(),
        visitorId,
        releaseId,
        type,
        blockId,
      }),
    }).catch(() => {});
  }
  const blockOf = (e: Element) =>
    e.closest<HTMLElement>("[data-block]")?.dataset.block;
  const eye = new IntersectionObserver(
    (list) => {
      send("visit"); // 새로 본 부분이 없어도 날짜가 바뀌었는지 확인한다. 같은 날이면 보내지 않는다.
      for (const e of list)
        // 이미 본 부분도 계속 지켜봐야 자정 뒤에 스크롤만 한 사람도 센다. 같은 기록은 send가 거른다.
        if (isSeen(e)) send("seen", blockOf(e.target));
    },
    { threshold: [0, 0.25, 0.5, 0.75, 1] },
  );
  const onClick = (e: MouseEvent) => {
    // 섹션 페이지에서는 신청 버튼만 센다. 화살표와 탭은 버튼으로 세지 않고, 서버도 받지 않는다.
    const button = (e.target as Element).closest?.(
      page === document ? "[data-block] button" : "[data-block] a[data-action]",
    );
    if (button) send("click", blockOf(button));
  };
  send("visit");
  // 버튼의 동작보다 먼저 기록한다.
  page.addEventListener("click", onClick, true);
  return () => {
    eye.disconnect();
    page.removeEventListener("click", onClick, true);
  };
}

// 창업자가 방문 기록을 켠 사이트의 방문을 보낸다. 켰는지 모르면 보내지 않는다.
export function useCollect(
  api: string,
  site?: { siteId: string; releaseId: string; collect?: boolean },
  // 섹션 페이지는 iframe 안의 문서를 넘긴다. 다 그려지기 전에는 비어 있다.
  page?: Document,
) {
  useEffect(() => {
    if (site?.collect && page)
      return watch(api, site.siteId, site.releaseId, page);
  }, [api, site, page]);
}
