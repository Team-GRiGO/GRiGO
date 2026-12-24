"use client";
import { useEffect, useState, useRef } from "react";
import { Brand, Landing, Spec } from "@grigo/renderer";
import {
  start,
  poll,
  report,
  proposal,
  publish,
  publicSite,
  Report,
  Proposal,
} from "./api";
import demo from "../../../fixtures/demo.json";

export default function Studio() {
  const [view, setView] = useState("a"),
    [prompt, setPrompt] = useState(demo.a.prompt);
  const [id, setId] = useState(""),
    [waiting, wait] = useState(false),
    [spec, edit] = useState<Spec>();
  const [revision, rev] = useState(1),
    [r, stats] = useState<Report>(),
    [p, compare] = useState<Proposal>();
  const [selected, select] = useState(false),
    [notice, say] = useState(""),
    [busy, lock] = useState(false);
  const [url, link] = useState(""),
    [version, active] = useState("v1");
  const writes = useRef(new Map<string, string>());
  function go(next: string) {
    setView(next);
    say("");
    link("");
  }
  function error(e: unknown) {
    say(String(e));
  }
  useEffect(() => {
    const last = sessionStorage.getItem("grigo-job");
    if (last) {
      setId(last);
      wait(true);
    }
  }, []);
  useEffect(() => {
    if (!id || !waiting) return;
    let stopped = false,
      timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const j = await poll(id);
        if (stopped) return;
        if (j.status === "succeeded") {
          edit(j.spec);
          rev(j.revision);
          wait(false);
        } else if (j.status === "failed")
          throw Error("생성 실패 · 입력을 확인하고 다시 시도하세요.");
        else timer = setTimeout(refresh, 500);
      } catch (e) {
        if (!stopped) {
          wait(false);
          sessionStorage.removeItem("grigo-job");
          error(e);
        }
      }
    }
    refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [id, waiting]);
  async function generate() {
    lock(true);
    say("");
    link("");
    try {
      const j = await start(prompt, crypto.randomUUID());
      setId(j.jobId);
      wait(true);
      sessionStorage.setItem("grigo-job", j.jobId);
    } catch (e) {
      error(e);
    } finally {
      lock(false);
    }
  }
  async function send(site: string, body: object) {
    lock(true);
    say("배포 요청 처리 중…");
    link("");
    const hash = JSON.stringify(body);
    const key = writes.current.get(hash) || crypto.randomUUID();
    writes.current.set(hash, key);
    try {
      const result = await publish(site, body, key);
      if (result.status === "failed") {
        writes.current.delete(hash);
        say("배포 실패 · 기존 공개본 유지 · " + result.requestId);
        return;
      }
      if (result.status === "pending") {
        say("배포 확인 대기 중 · 다시 눌러 조회하세요 · " + result.requestId);
        return;
      }
      say("배포 요청 " + result.requestId + " · " + result.status);
      if (result.status === "live") {
        link(result.publicUrl);
        if (site === "b") active("v2");
      }
    } catch (e) {
      error(e);
    } finally {
      lock(false);
    }
  }
  const series = r?.dailyVisitors || [],
    today = series.at(-1) ?? 0,
    prev = series.at(-2) ?? 0;
  return (
    <>
      <nav>
        <Brand />
        <div className="tabs">
          <button
            disabled={busy}
            className={view === "a" ? "active" : ""}
            onClick={() => go("a")}
          >
            A · 제작 {waiting ? "…" : ""}
          </button>
          <a href={publicSite("b", version)} target="_blank" rel="noreferrer">
            B · 공개 사이트 ↗
          </a>
          <button
            disabled={busy}
            className={view !== "a" ? "active" : ""}
            onClick={() => {
              go("b");
              report().then(stats).catch(error);
            }}
          >
            B · 대시보드
          </button>
        </div>
      </nav>
      <main>
        {view === "a" ? (
          <>
            <small>01 / STUDIO　·　창업자 A</small>
            <h1>어떤 수업을 소개할까요?</h1>
            <div className="grid">
              <section className="panel">
                <b>랜딩페이지 한 장 만들기</b>
                <textarea
                  aria-label="생성 요청"
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                />
                <button
                  className="primary"
                  disabled={busy || waiting || !prompt.trim()}
                  onClick={generate}
                >
                  {waiting ? "생성 중…" : "페이지 생성 →"}
                </button>
                <p>
                  로컬 예제 응답을 사용합니다. 생성 중에 B 사이트를 둘러보세요.
                </p>
                {id && <small>JOB　{id.slice(0, 12)}</small>}
                {spec && (
                  <>
                    <p>
                      제목을 편집하고 카드를 드래그하거나 ↕ 버튼으로 옮기세요.
                    </p>
                    <button
                      className="primary"
                      disabled={busy || waiting}
                      onClick={() => send("a", { jobId: id, revision, spec })}
                    >
                      배포
                    </button>
                  </>
                )}
              </section>
              <div>
                {spec ? (
                  <Landing spec={spec} edit={edit} label="A / 편집 중" />
                ) : (
                  <div className="hero">
                    <small>PREVIEW</small>
                    <h2>{waiting ? "초안을 만들고 있어요" : "미리보기"}</h2>
                    <p>생성이 끝나면 이곳에서 바로 수정할 수 있어요.</p>
                  </div>
                )}
              </div>
            </div>
          </>
        ) : view === "b" ? (
          r && (
            <>
              <small>
                02 / DASHBOARD　·　창업자 B　·　합성 데이터 {r.asOf}
              </small>
              <h1>주말 코딩 클래스</h1>
              <div className="hero">
                <small>GRiGO ASSISTANT</small>
                <h2>반갑습니다. 오늘 방문자는 {today}명입니다.</h2>
                <p>
                  전일 {prev}명 대비{" "}
                  {prev
                    ? (((today - prev) / prev) * 100).toFixed(0) + "%"
                    : "비교 불가"}{" "}
                  · 결제 {r.payments}건입니다. 가장 많이 기록된 신청 코드 오류를
                  살펴볼까요?
                </p>
                <button
                  className="primary"
                  onClick={() =>
                    proposal(r.reportId)
                      .then((value) => {
                        compare(value);
                        select(false);
                        go("review");
                      })
                      .catch(error)
                  }
                >
                  개선 시안 보기 →
                </button>
              </div>
              <div className="grid">
                <section className="panel">
                  <b>최근 7일 방문자 · 명</b>
                  <div className="chart">
                    {series.map((v, i) => (
                      <div
                        key={i}
                        style={{
                          height:
                            Math.max(18, (100 * v) / Math.max(...series, 1)) +
                            "%",
                        }}
                      >
                        {v}
                      </div>
                    ))}
                  </div>
                </section>
                <section className="panel">
                  <b>유형별 발생 건수</b>
                  {Object.entries(r.incidents).map(([k, v]) => (
                    <p className="row" key={k}>
                      {
                        (
                          {
                            CODE_FORMAT_INVALID: "신청 코드 형식 오류",
                            PAGE_TIMEOUT: "페이지 응답 지연",
                            PAYMENT_FAILED: "결제 실패",
                          } as Record<string, string>
                        )[k]
                      }
                      <b>{v}건</b>
                    </p>
                  ))}
                </section>
              </div>
            </>
          )
        ) : (
          p && (
            <>
              <small>03 / REVIEW　·　B　·　사전 준비 후보</small>
              <h1>신청 전에 코드 형식을 알려주세요</h1>
              <p>
                형식 오류 {r?.incidents.CODE_FORMAT_INVALID}건이 기록됐어요.
                버튼 앞에 예시를 보여주는 안입니다. 실제 효과는 적용 후 확인해야
                합니다.
              </p>
              <div className="grid">
                <Landing spec={p.current} label="V1 / 기존" />
                <div className={selected ? "selected" : ""}>
                  <Landing spec={p.candidate} label="V2 / 후보" />
                </div>
              </div>
              <div className="row">
                <button onClick={() => go("b")}>← 보고서</button>
                <button
                  className="primary"
                  disabled={busy}
                  onClick={() =>
                    selected
                      ? send("b", {
                          proposalId: p.proposalId,
                          candidateHash: p.candidateHash,
                          baseRelease: p.baseRelease,
                        })
                      : select(true)
                  }
                >
                  {selected ? "V2 적용" : "개선안 선택"}
                </button>
              </div>
            </>
          )
        )}
        {notice && (
          <div className="notice" role="status">
            {notice}{" "}
            {url && (
              <a href={url} target="_blank" rel="noreferrer">
                공개 페이지 확인 ↗
              </a>
            )}
          </div>
        )}
      </main>
    </>
  );
}
