"use client";
import { useEffect, useRef, useState } from "react";
import { Apply, Landing, Brand, isSections, offline, Sections, Spec } from "@grigo/renderer";
import demo from "../../../fixtures/demo.json";
import { Closed } from "./closed";
import { markOwner, useCollect } from "./collect";
import { Broken, Missing } from "./status";
const api = (
  process.env.NEXT_PUBLIC_RUNTIME_API || "http://127.0.0.1:8001"
).replace(/\/$/, "");
const realLogin = !offline && process.env.NEXT_PUBLIC_AUTH_MODE === "oauth";
const staticPublish = process.env.NEXT_PUBLIC_STATIC_PUBLISH === "1";
type PublicPage = { path: string; title: string; spec?: Spec };
type PublicSite = {
  pages?: PublicPage[];
  formVersion?: string;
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
  const [site, set] = useState<PublicSite>();
  const form = useRef<HTMLDialogElement>(null);
  const [member, user] = useState(""),
    [message, say] = useState(""),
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
    if (!staticPublish && host && !["api", "www", "origin", "studio"].includes(host)) {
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
    markOwner(id);
    if (params.has("loginError"))
      say("로그인을 완료하지 못했어요. 다시 로그인해 주세요.");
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
      set({ siteId: id, releaseId, spec });
      return;
    }
    fetch(api + "/sites/" + id, { cache: "no-store" })
      .then((r) => {
        if (r.status === 404) return show("missing");
        // 서버 장애로 온 503은 점검 중으로 보여주지 않는다.
        if (r.status === 503)
          return r.json().then((e) => {
            if (e.errorCode !== "SITE_UNPUBLISHED") throw Error();
            show("closed");
          });
        if (!r.ok) throw Error();
        return r.json().then(set);
      })
      .catch(() => show("broken"));
    if (id === "founder-b")
      fetch(api + "/auth/me", { credentials: "include" })
        .then((r) => r.json())
        .then((m) => user(m.provider || ""))
        .catch(() => say("로그인 상태 확인 실패"));
  }, []);
  async function logout() {
    say("");
    try {
      if (!offline) {
        const res = await fetch(api + "/auth/logout", {
          method: "POST",
          credentials: "include",
        });
        if (!res.ok) throw Error();
      }
      user("");
    } catch {
      say("로그아웃하지 못했어요.\n잠시 후 다시 눌러 주세요.");
    }
  }
  function apply() {
    if (site?.formVersion) form.current?.showModal();
    else say(site?.spec.form ? "지금은 신청을 받지 않아요." : isDemo ? "신청 기능은 후속 범위입니다." : "지금은 신청할 수 없어요.");
  }
  // 신청하는 사이에 폼이 바뀌었을 때 새 폼을 받는다. 더는 받지 않으면 보던 폼을 그대로 둔다.
  async function renew() {
    const next = await fetch(api + "/sites/" + site!.siteId, { cache: "no-store" });
    const found = next.ok ? await next.json() : {};
    if (found.formVersion) set(found);
    return !!found.formVersion;
  }
  const dialog = site?.formVersion && site.spec.form && (
    <Apply
      pop={form}
      send={(body, key) =>
        fetch(api + "/sites/" + site.siteId + "/submissions", {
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
  if (instead === "closed") return <Closed />;
  if (instead === "missing") return <Missing />;
  if (instead === "broken") return <Broken />;
  const isDemo = !staticPublish && site?.current === undefined && !realLogin;
  if (site && sections)
    return (
      <>
        {notice}
        <PageMenu site={site} />
        <Sections spec={site.spec} full onApply={apply} onReady={ready} />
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
      {site?.current === undefined && !staticPublish && site && (
        <nav>
          <Brand />
          <small>
            {isDemo ? site.siteId + " / " + site.releaseId : site.spec.siteName}
          </small>
        </nav>
      )}
      <main>
        <div className="center">
          {site && (
            <Landing
              spec={site.spec}
              label={isDemo ? site.releaseId : site.spec.siteName || ""}
              onApply={apply}
            />
          )}
          {dialog}
          {site?.current === undefined && site?.siteId === "founder-b" && (
            <section className="panel">
              <h3>수강생 로그인{realLogin ? "" : " · Mock"}</h3>
              {member ? (
                <button onClick={logout}>{member} · 로그아웃</button>
              ) : (
                <div className="tabs">
                  {(process.env.NEXT_PUBLIC_ENABLE_NAVER === "1"
                    ? ["kakao", "google", "naver"]
                    : ["kakao", "google"]
                  ).map((k) => (
                    <button
                      key={k}
                      onClick={() =>
                        offline
                          ? user(k)
                          : location.assign(api + "/auth/" + k + "/start")
                      }
                    >
                      {k === "kakao"
                        ? "카카오"
                        : k === "google"
                          ? "Google"
                          : "네이버"}{" "}
                      로그인
                    </button>
                  ))}
                </div>
              )}
            </section>
          )}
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
