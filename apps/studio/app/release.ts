import { useEffect, useRef, useState } from "react";
import type { Spec } from "@grigo/renderer";
import {
  addressOf,
  domainPublishing,
  domains,
  namedAddress,
  closedUntil,
  GIVE_UP_MS,
  hashOf,
  publishedHash,
  type ReleaseResult,
  RETRY_MS,
  statusOf,
} from "./api";
import { TAB } from "./tab";

export const LINK_TARGET_CHANGED =
  "연결한 신청·예약 또는 상품·서비스 상태가 바뀌어 공개하지 못했어요. 버튼이 연결된 곳을 확인한 뒤 다시 공개해 주세요.";

// 접수 후 연결 상태가 바뀌면 초안 공개와 개선 시안 적용 모두 기존 공개본을 유지한다.
export function publishFailure({ errorCode, requestId }: ReleaseResult, own: boolean) {
  if (!own && errorCode !== "LINK_TARGET_CHANGED")
    return "공개 실패 · 기존 공개본 유지 · " + requestId;
  const reason = errorCode === "LINK_TARGET_CHANGED" ? LINK_TARGET_CHANGED : "공개하지 못했어요.";
  return reason + "\n방문자에게 보이는 화면은 바뀌지 않았어요.\n접수 번호 " + requestId;
}

// 창업자 사이트의 공개 상태. edited는 공개한 뒤 고친 내용이 아직 반영되지 않은 것이고,
// new는 공개한 뒤 페이지를 새로 만든 것이다.
export type Release = "draft" | "live" | "edited" | "new" | "closed";

export const reopenExpired = (until: string) => Date.now() >= Date.parse(until);

// spec은 지금 화면의 초안이다. 공개한 내용과 비교해 상태를 정한다.
export function useRelease(site: string, spec?: Spec) {
  // 마지막으로 공개한 내용과 주소. 공개를 내려도 다시 열 수 있게 남겨 둔다.
  // 새로고침한 뒤에는 서버의 이력에서 해시만 알 수 있고, 같은 초안을 찾으면 spec을 채운다.
  const [published, setPublished] = useState<{
      url: string;
      spec?: Spec;
      hash?: string;
      requestId?: string;
    }>(),
    // 새로 만든 뒤 아직 공개하지 않은 페이지인지
    [fresh, setFresh] = useState(false),
    // 공개를 내렸으면 바로 다시 열 수 있는 마지막 시각
    [closed, setClosed] = useState(""),
    // 이 화면에서 공개하거나 내리거나 다시 열었는지. 그 뒤에 온 서버 조회는 더 오래된 것이다.
    acted = useRef(false);
  // 열린 탭에서도 기한에 맞춰 다시 열기 대신 공개하기를 표시한다.
  const [, refresh] = useState(0);
  useEffect(() => {
    if (!closed || reopenExpired(closed)) return;
    const timer = setTimeout(() => refresh(Date.now()), Date.parse(closed) - Date.now());
    return () => clearTimeout(timer);
  }, [closed]);
  const release: Release =
    !published || (closed && reopenExpired(closed))
      ? "draft"
      : closed
        ? "closed"
        : published.spec === spec
          ? "live"
          : fresh
            ? "new"
            : "edited";
  // 지금 초안을 공개했으니 다음부터는 같은 페이지를 고친 것이다.
  function settle() {
    setFresh(false);
    sessionStorage.removeItem(TAB.fresh);
  }
  // 새로고침하거나 다시 로그인해도 공개한 상태를 잊지 않게 서버의 공개 이력에서 되살린다.
  useEffect(() => {
    if (!site) return;
    const since = Date.now();
    let stopped = false,
      timer: ReturnType<typeof setTimeout>;
    async function restore() {
      try {
        const hash = await publishedHash(site);
        if (!hash || stopped) return;
        const [until, addresses] = await Promise.all([
          closedUntil(site),
          domainPublishing ? domains(site) : undefined,
        ]);
        if (stopped || acted.current) return;
        setPublished({ url: addresses?.primary ? namedAddress(addresses.primary) : addressOf(site), hash });
        setClosed(until);
      } catch (e) {
        const status = statusOf(e);
        if (stopped || (status && status < 500)) return;
        if (Date.now() - since < GIVE_UP_MS)
          timer = setTimeout(restore, RETRY_MS);
      }
    }
    restore();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [site]);
  // 되살린 공개본이 지금 초안과 같은 내용이면 고친 것이 없는 상태다.
  useEffect(() => {
    if (!spec || !published?.hash || published.spec) return;
    let stopped = false;
    hashOf(spec).then((hash) => {
      if (stopped || hash !== published.hash) return;
      setPublished({ ...published, spec });
      settle();
    });
    return () => {
      stopped = true;
    };
  }, [spec, published]);
  return {
    published,
    closed,
    release,
    // 방문자가 사이트를 볼 수 있는지. 고친 뒤에도 마지막으로 공개한 내용이 보인다.
    open: release !== "draft" && release !== "closed",
    // 초안이 바뀌면 새로 만든 페이지인지 탭에 남긴 표시를 다시 읽는다.
    readFresh: () => setFresh(!!sessionStorage.getItem(TAB.fresh)),
    // 다른 요청이나 다른 창에서 지금 초안의 공개가 끝난 것을 뒤늦게 알았다.
    shipped() {
      sessionStorage.removeItem(TAB.sent);
      settle();
    },
    // 새로 만들지 못해 이전 초안이 남으면 표시도 그 초안의 것으로 되돌린다.
    keepFresh() {
      if (fresh) sessionStorage.setItem(TAB.fresh, "1");
      else sessionStorage.removeItem(TAB.fresh);
    },
    restored(url: string, hash: string, requestId: string) {
      // B의 개선안 이력은 Studio 초안의 공개 상태와 별개다.
      if (site === "b") return;
      acted.current = true;
      setPublished({ url, hash, requestId });
      setClosed("");
    },
    done(url: string, requestId?: string, liveSpec = spec) {
      acted.current = true;
      setPublished({ spec: liveSpec, url, requestId });
      settle();
      setClosed("");
    },
    takeDown(until: string) {
      acted.current = true;
      setClosed(until);
    },
    reopen(url?: string) {
      if (url) setPublished((previous) => previous && { ...previous, url });
      acted.current = true;
      setClosed("");
    },
  };
}
