"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { Apply, Landing, isSections, offline, Sections, Spec } from "@grigo/renderer";
import { stagingRevision } from "../../../packages/renderer/staging-mark";
import demo from "../../../fixtures/demo.json";
import { Booking, comeBack, MINE, MyBookings } from "./booking";
import { Closed } from "./closed";
import { TrialCheckout } from "./trial-checkout";
import { markOwner, useCollect } from "./collect";
import { Login } from "./login";
import { Broken, Loading, Missing } from "./status";
import { TrialAddress } from "./trial-address";
const api = (
  process.env.NEXT_PUBLIC_RUNTIME_API || "http://127.0.0.1:8001"
).replace(/\/$/, "");
const realLogin = !offline && process.env.NEXT_PUBLIC_AUTH_MODE === "oauth";
const staticPublish = process.env.NEXT_PUBLIC_STATIC_PUBLISH === "1";
function formsOrigin(raw?: string) {
  if (!raw) return api;
  try {
    const url = new URL(raw);
    const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
    if (
      (url.protocol === "https:" || (local && url.protocol === "http:")) &&
      !url.username &&
      !url.password &&
      url.pathname === "/" &&
      !url.search &&
      !url.hash
    )
      return url.origin;
  } catch {
    // 잘못된 주소는 빌드 시 지정한 공개 API 주소를 그대로 쓴다.
  }
  return api;
}
type PublicPage = { path: string; title: string; spec?: Spec };
type PublicSite = {
  pages?: PublicPage[];
  formVersion?: string;
  // 정적 공개본에서 신청을 보낼 공개 API 출처. 없으면 NEXT_PUBLIC_RUNTIME_API를 쓴다.
  formsApi?: string;
  // 방문자 로그인을 받는 동안만 온다.
  login?: boolean;
  current?: string;
  status?: string;
  spec: Spec;
  releaseId: string;
  siteId: string;
  // 창업자가 방문 기록을 켰는지. 공개 API가 알려주기 전에는 세지 않는다.
  collect?: boolean;
};

function PageMenu({ site }: { site?: PublicSite }) {
  if (!site?.pages?.length) return null;
  return (
    <nav className="public-pages" aria-label="페이지 이동">
      <a href="/" aria-current={!site.current ? "page" : undefined}>
        홈
      </a>
      {site.pages.map(({ path, title }) => (
        <a
          key={path}
          href={"/" + encodeURIComponent(path)}
          aria-current={site.current === path ? "page" : undefined}
        >
          {title}
        </a>
      ))}
    </nav>
  );
}

export default function Runtime() {
  const [trialSite, setTrialSite] = useState("");
  const [site, set] = useState<PublicSite>();
  const publicPhoto = useCallback((id: string) => staticPublish
    ? "/sections/photos/" + id.slice(6) + ".webp"
    : api + "/sites/" + encodeURIComponent(site?.siteId ?? "") + "/images/" + id,
  [site?.siteId]);
  const form = useRef<HTMLDialogElement>(null),
    loginPop = useRef<HTMLDialogElement>(null),
    bookPop = useRef<HTMLDialogElement>(null),
    minePop = useRef<HTMLDialogElement>(null);
  // 예약을 받고 있는지와, 예약하기를 누른 횟수
  const [booking, setBooking] = useState(false),
    [asked, book] = useState(0),
    // 로그인한 방문자의 예약이 있는지와, 내 예약을 누른 횟수
    [has, setHas] = useState(false),
    [askedMine, mine] = useState(0),
    // 공개를 내렸지만 앞으로의 예약이 남은 사이트
    [waiting, wait] = useState("");
  const [message, say] = useState(""),
    // 사이트 대신 보여줄 화면
    [instead, show] = useState<"" | "closed" | "missing" | "broken">("");
  // 섹션 페이지가 다 그려진 iframe의 문서
  const [drawn, ready] = useState<Document>();
  const sections = !!site && isSections(site.spec);
  const [consent, decide] = useState<boolean>();
  useEffect(() => {
    if (!site?.collect) return;
    try {
      const choice = localStorage.getItem("grigo-visit-"+site.siteId)==="owner" ? "no" : sessionStorage.getItem("analytics-"+site.siteId);
      decide(choice===null ? undefined : choice==="yes");
    } catch { decide(false); }
  }, [site]);
  function answer(yes:boolean) {
    try {sessionStorage.setItem("analytics-"+site!.siteId,yes?"yes":"no");} catch {return decide(false);}
    decide(yes);
  }
  const notice = site?.collect && !new URL(location.href).searchParams.has("preview") && consent===undefined && <aside style={{position:"fixed",bottom:12,left:12,right:12,zIndex:10000,background:"white",color:"#172438",padding:16,borderRadius:12,boxShadow:"0 2px 18px #0002"}}>
    사이트 개선을 위해 이 탭에서 방문, 화면 노출·체류, 클릭, 기기와 유입 유형을 기록해도 될까요? 재방문 확인을 위해 이 브라우저에 마지막 방문 시각을 저장하고 최근 30일만 비교해요.
    <button onClick={()=>answer(false)}>거절</button> <button onClick={()=>answer(true)}>동의</button>
  </aside>;
  useCollect(api, consent ? site : undefined, sections ? drawn : site && document);
  useEffect(() => {
    if (!site) return;
    const page = site.pages?.find((item) => item.path === site.current);
    document.title =
      [page?.title, site.spec.siteName].filter(Boolean).join(" · ") || "GRiGO";
  }, [site]);
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const host = /^([a-z0-9-]+)[.]grigo[.]site$/.exec(location.hostname)?.[1];
    const staging = host === "staging" && api === "https://staging.grigo.site"
      && location.origin === api && stagingRevision();
    if (!staticPublish && !staging && host && !["api", "www", "origin", "studio"].includes(host)) {
      show("missing");
      return;
    }
    if (staticPublish) {
      const path = location.pathname.replace(/^[/]|[/]$/g, "");
      if (path && !/^[a-z0-9][a-z0-9-]{0,62}$/.test(path)) {
        show("missing");
        return;
      }
      const endpoint = "/__published.json";
      fetch(endpoint, { cache: "no-store" })
        .then(async (response) => {
          if (response.status === 404) return show("missing");
          const data: PublicSite & { errorCode?: string } =
            await response.json();
          if (data.status === "closed" || data.errorCode === "SITE_UNPUBLISHED")
            return show("closed");
          if (!response.ok) throw Error();
          const spec =
            path
              ? data.pages?.find((item) => item.path === path)?.spec
              : data.spec;
          if (!spec) return show("missing");
          markOwner(data.siteId);
          set({
            ...data,
            spec,
            // 신청 폼은 대표 페이지에서만 연다(runtime.py의 published_page와 같은 규칙).
            formVersion: path ? undefined : data.formVersion,
            current: path,
            collect: false,
          });
        })
        .catch(() => show("broken"));
      return;
    }
    const id = params.get("site") || "founder-b";
    if (
      !["founder-a", "founder-b"].includes(id) &&
      (offline || !/^founder-[0-9a-f]{32}$/.test(id))
    ) {
      show("missing");
      return;
    }
    if (process.env.NEXT_PUBLIC_TRIAL_PAYMENTS === "1" && !offline && !staticPublish && params.get("checkout") === "trial")
      setTrialSite(id);
    markOwner(id);
    if (params.has("denied")) say("로그인 동의를 취소했습니다.");
    if (offline) {
      const releaseId = params.get("preview") || "v1";
      if (releaseId === "closed") return show("closed");
      let spec =
        id === "founder-b"
          ? releaseId === "v2"
            ? demo.b.candidate
            : demo.b.current
          : demo.a.spec;
      if (id === "founder-a" && location.hash) {
        try {
          const parsed: Spec = JSON.parse(
            decodeURIComponent(location.hash.slice(1)),
          );
          const blocks = parsed.blocks;
          if (
            blocks.length !== demo.a.spec.blocks.length ||
            new Set(blocks.map((b) => b.id)).size !== blocks.length
          )
            throw Error();
          spec = {
            ...demo.a.spec,
            blocks: blocks.map((b) => {
              const orig = demo.a.spec.blocks.find((x) => x.id === b.id);
              if (
                !orig ||
                typeof b.text !== "string" ||
                !b.text.trim() ||
                b.text.length > 400
              )
                throw Error();
              return { ...orig, text: b.text };
            }),
          };
        } catch {
          say("편집본을 읽을 수 없습니다.");
          return;
        }
      }
      set({ siteId: id, releaseId, spec, login: id === "founder-b" });
      return;
    }
    fetch(api + "/sites/" + id, { cache: "no-store" })
      .then((r) => {
        if (r.status === 404) return show("missing");
        // 서버 장애로 온 503은 점검 중으로 보여주지 않는다.
        if (r.status === 503)
          return r.json().then((e) => {
            if (e.errorCode !== "SITE_UNPUBLISHED") throw Error();
            if (e.bookings) {
              wait(id);
              if (params.has("loginError")) say("로그인을 완료하지 못했어요. 다시 로그인해 주세요.");
            }
            show("closed");
          });
        if (!r.ok) throw Error();
        return r.json().then((found: PublicSite) => {
          set(found);
          // 예약은 로그인을 받는 사이트에서만 켤 수 있다. 확인하지 못하면 버튼을 보여주지 않는다.
          if (found.login)
            fetch(api + "/sites/" + id + "/booking", { cache: "no-store" })
              .then((res) => (res.ok ? res.json() : { open: false }))
              .then(({ open }) => setBooking(open))
              .catch(() => {});
          if (params.has("loginError"))
            say(
              found.login
                ? "로그인을 완료하지 못했어요. 다시 로그인해 주세요."
                : "지금은 로그인을 받지 않아요.",
            );
        });
      })
      .catch(() => show("broken"));
  }, []);
  function apply() {
    if (site?.current && site.spec.form)
      return say("신청은 홈에서 할 수 있어요. 페이지 이동 메뉴의 홈을 눌러 주세요.");
    if (site?.formVersion) form.current?.showModal();
    // 신청 폼이 없는 사이트는 신청 버튼으로 예약을 받는다.
    else if (booking && !site?.spec.form) book((n) => n + 1);
    else say(site?.spec.form ? "지금은 신청을 받지 않아요." : "지금은 온라인 신청을 받지 않고 있어요.");
  }
  // 신청하는 사이에 폼이 바뀌었을 때 새 폼을 받는다. 더는 받지 않으면 보던 폼을 그대로 둔다.
  async function renew() {
    if (staticPublish) {
      const next = await fetch("/__published.json", { cache: "no-store" });
      const found: PublicSite = next.ok ? await next.json() : ({} as PublicSite);
      if (!site?.current && found.formVersion && found.spec) {
        set({ ...found, spec: found.spec, current: "", collect: false });
        return true;
      }
      return false;
    }
    const next = await fetch(api + "/sites/" + site!.siteId, { cache: "no-store" });
    const found = next.ok ? await next.json() : {};
    if (found.formVersion) set(found);
    return !!found.formVersion;
  }
  const submitOrigin = formsOrigin(site?.formsApi);
  const checkout = process.env.NEXT_PUBLIC_TRIAL_PAYMENTS === "1" && !offline && !staticPublish && site && (
    <TrialCheckout key={site.siteId} api={api} site={site.siteId} color={site.spec.brandColor} />
  );
  const dialog = site?.formVersion && site.spec.form && (
    <Apply
      pop={form}
      send={(body, key) =>
        fetch(submitOrigin + "/sites/" + site.siteId + "/submissions", {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        })
      }
      form={site.spec.form}
      version={site.formVersion}
      color={site.spec.brandColor}
      renew={renew}
    />
  );
  const directions = process.env.NEXT_PUBLIC_TRIAL_CONNECTIONS === "1" &&
    !realLogin && !staticPublish && !offline && site && (
      <TrialAddress key={site.siteId} site={site.siteId} api={api} color={site.spec.brandColor} />
    );
  const openLogin = () => loginPop.current?.showModal();
  const member = site?.login ? site.siteId : waiting;
  const login = member && (
    <>
      <Login
        api={api}
        site={member}
        color={site?.spec.brandColor}
        real={realLogin}
        say={say}
        pop={loginPop}
        bar={!waiting}
        // 예약이나 내 예약 창에서 연 로그인이면 돌아와서 그 창을 다시 연다.
        onStart={() => {
          if (minePop.current?.open) comeBack(member + MINE);
          else if (bookPop.current?.open) comeBack(member);
        }}
        onMember={() =>
          !offline &&
          fetch(api + "/sites/" + member + "/bookings", { credentials: "include", cache: "no-store" })
            .then((res) => (res.ok ? res.json() : { items: [] }))
            .then(({ items }) => setHas(items.length > 0))
            .catch(() => {})
        }
        onMine={booking || has ? () => mine((n) => n + 1) : undefined}
        onBook={booking ? () => book((n) => n + 1) : undefined}
      />
      <MyBookings
        api={api}
        site={member}
        color={site?.spec.brandColor}
        asked={askedMine}
        pop={minePop}
        onLogin={openLogin}
      />
      {booking && site && (
        <Booking
          api={api}
          site={site.siteId}
          color={site.spec.brandColor}
          asked={asked}
          pop={bookPop}
          onLogin={openLogin}
        />
      )}
    </>
  );
  if (instead === "closed")
    return (
      <>
        {login}
        <Closed>
          {waiting && (
            <button type="button" onClick={() => mine((n) => n + 1)}>
              내 예약 확인
            </button>
          )}
          {waiting && message && <p role="status">{message}</p>}
        </Closed>
        {trialSite && <TrialCheckout key={trialSite} api={api} site={trialSite} />}
      </>
    );
  if (instead === "missing") return <Missing />;
  if (instead === "broken") return <Broken />;
  // 모의 모드는 기다리지 않는다. 편집본을 읽지 못하면 아래에서 그 안내만 보여준다.
  if (!site && !offline) return <Loading />;
  if (site && sections)
    return (
      <>
        {notice}
        <PageMenu site={site} />
        {checkout}
        {login}
        {directions}
        <Sections
          spec={site.spec}
          full
          onApply={apply}
          onReady={ready}
          photoSource={publicPhoto}
        />
        {dialog}
        {message && (
          <p className="section-say" role="status">
            {message}
          </p>
        )}
      </>
    );
  return (
    <>
      {notice}
      <PageMenu site={site} />
      {checkout}
      {login}
      <main>
        <div className="center">
          {site && (
            <Landing
              spec={site.spec}
              label=""
              onApply={apply}
            />
          )}
          {directions}
          {dialog}
          {message && (
            <p role="status" style={{ whiteSpace: "pre-line" }}>
              {message}
            </p>
          )}
        </div>
      </main>
    </>
  );
}
