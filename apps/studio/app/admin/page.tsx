"use client";

import { useCallback, useEffect, useState } from "react";
import { control } from "../api";
import { Incidents, returnTabKey } from "./incidents";
import {
  adminRequest, isAccessError, localTime, SupportList, SupportRequest, WorkControls,
  type Blocks, type Overview, type SupportRow,
} from "./operations";
import styles from "./page.module.css";

const tabs = ["현황", "작업 기록", "방문 및 전환율", "사용량과 비용", "작업 제어", "장애", "고객지원"] as const;
type Tab = (typeof tabs)[number];
type Operator = { role: "admin" | "viewer"; userId: string };
type Task = {
  id: string;
  siteId: string;
  kind: string;
  type: string | null;
  createdAt: string | null;
  outcome: string;
  jobId?: string | null;
};
type Status = "loading" | "login" | "forbidden" | "error" | "ready";

function blockStatus(blocked: Blocks) {
  return (
    "AI " +
    (blocked.ai ? "중지" : "허용") +
    " · 게시 " +
    (blocked.publish ? "중지" : "허용")
  );
}

export default function AdminPage() {
  const [tab, setTab] = useState<Tab>("현황");
  const [status, setStatus] = useState<Status>("loading");
  const [operator, setOperator] = useState<Operator | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [support, setSupport] = useState<SupportRow[] | null>(null);
  const [supportId, setSupportId] = useState<string | null>(null);
  const [task, setTask] = useState<Task | null>(null);
  const [selection, setSelection] = useState<{ siteId: string; target: keyof Blocks } | null>(null);
  const [accessChanged, setAccessChanged] = useState(false);
  const [loginResult, setLoginResult] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState(false);

  const recheckAccess = useCallback(() => {
    setSupportId(null);
    setAccessChanged(true);
    setStatus("loading");
    setRetry((value) => value + 1);
  }, []);

  function navigate(item: Tab) {
    if (item !== tab) setStatus("loading");
    setTab(item);
    setSupportId(null);
    setTask(null);
    setAccessChanged(false);
  }

  useEffect(() => {
    const url = new URL(window.location.href);
    const result = url.searchParams.get("login");
    if (result !== null) {
      setLoginResult(result);
      url.searchParams.delete("login");
      window.history.replaceState(window.history.state, "", url);
    }
  }, []);

  useEffect(() => {
    try {
      const saved = tabs.find((item) => item === sessionStorage.getItem(returnTabKey));
      sessionStorage.removeItem(returnTabKey);
      if (saved) setTab(saved);
    } catch {
      // 저장소를 쓸 수 없으면 현황 탭을 그대로 연다.
    }
  }, []);

  useEffect(() => {
    const request = new AbortController();
    async function load() {
      setStatus("loading");
      setOverview(null);
      setTasks([]);
      setSupport(null);
      try {
        const options = { signal: request.signal };
        const current = await adminRequest<Operator>("me", options);
        if (request.signal.aborted) return;
        setOperator(current);
        const [summary, rows, requests] = await Promise.all([
          tab === "현황" || tab === "작업 제어" ? adminRequest<Overview>("overview", options) : null,
          tab === "작업 기록" ? adminRequest<Task[]>("tasks", options) : [],
          tab === "현황" || tab === "고객지원"
            ? adminRequest<SupportRow[]>("support/requests", options).catch((error) => {
                if (tab === "고객지원" || isAccessError(error)) throw error;
                return null;
              })
            : null,
        ]);
        if (request.signal.aborted) return;
        setOverview(summary);
        setTasks(rows);
        setSupport(requests);
        setStatus("ready");
      } catch (error) {
        if (request.signal.aborted) return;
        if (error === 401 || error === 403) setOperator(null);
        setStatus(
          error === 401 ? "login" : error === 403 ? "forbidden" : "error",
        );
      }
    }
    void load();
    return () => request.abort();
  }, [tab, retry]);

  async function logout() {
    setSigningOut(true);
    setLogoutError(false);
    try {
      await adminRequest("logout", { method: "POST" });
      setOperator(null);
      setOverview(null);
      setTasks([]);
      setSupport(null);
      setSupportId(null);
      setStatus("login");
    } catch {
      setLogoutError(true);
    } finally {
      setSigningOut(false);
    }
  }

  return (
    <main className={styles.page}>
      <header className={styles.header}>
        <h1>GRiGO 운영</h1>
        {operator && (
          <div className={styles.actions}>
            <span>{operator.role === "admin" ? "운영자" : "조회 전용"}</span>
            <button
              disabled={signingOut || status === "loading"}
              onClick={logout}
            >
              로그아웃
            </button>
          </div>
        )}
      </header>
      {logoutError && (
        <p role="alert">로그아웃하지 못했습니다. 다시 시도해 주세요.</p>
      )}
      {status === "loading" && (
        <p role="status">운영자 접근을 확인하는 중입니다.</p>
      )}
      {status === "login" && (
        <section className={styles.panel}>
          <h2>운영자 인증 필요</h2>
          {loginResult === "failed" && (
            <p role="alert">
              인증을 완료하지 못했습니다. 다시 로그인해 주세요.
            </p>
          )}
          {loginResult === "denied" && (
            <p role="alert">이 계정에 운영자 접근 권한이 없습니다.</p>
          )}
          <p>
            <a href={control() + "/v1/admin/cognito/start"}>
              운영자 계정으로 로그인
            </a>
          </p>
          <p>
            처음 로그인하는 지정 운영자는 Cognito 로그인 화면에서 임시
            비밀번호를 변경하고 인증 앱을 등록한 뒤, 앱에 표시된 6자리 코드를
            입력해 등록을 확인해 주세요.
          </p>
          <p>
            운영자 세션이 만료되면 다시 로그인해 주세요. 계정에 접속할 수 없거나
            인증 기기를 잃어버렸다면 지정 관리자에게 문의해 주세요.
          </p>
          <p>
            인증 앱으로 본인 확인을 마친 뒤에도 운영 화면을 이용하려면 운영자
            접근 권한이 필요합니다.
          </p>
          <button disabled={signingOut} onClick={() => setRetry(retry + 1)}>
            접근 다시 확인
          </button>
        </section>
      )}
      {status === "forbidden" && (
        <p role="alert">이 운영 화면에 접근할 권한이 없습니다.</p>
      )}
      {status === "error" && (
        <section className={styles.panel}>
          <p role="alert">운영 정보를 불러오지 못했습니다.</p>
          <button disabled={signingOut} onClick={() => setRetry(retry + 1)}>
            다시 시도
          </button>
        </section>
      )}
      {operator && (
        <>
          <nav className={styles.tabs} aria-label="운영 메뉴">
            {tabs.map((item) => (
              <button
                key={item}
                aria-current={tab === item ? "page" : undefined}
                disabled={signingOut}
                onClick={() => {
                  if (item === tab) return;
                  setSelection(null);
                  navigate(item);
                }}
              >
                {item}
              </button>
            ))}
          </nav>
          {status === "ready" && (
            <section className={styles.panel} aria-label={tab}>
              <h2>{tab}</h2>
              {accessChanged && <p role="alert">변경 권한을 다시 확인했습니다. 현재 역할을 확인해 주세요.</p>}
              {tab === "현황" && overview && (
                <>
                  <button className={styles.summaryCard} onClick={() => navigate("고객지원")}>
                    <strong>지원 요청</strong>
                    <span>{support ? "미해결 " + support.filter((row) => row.status !== "resolved").length + "건" : "요청 수 조회 실패"}</span>
                  </button>
                  <p>조회 시각 {localTime(overview.asOf)} KST</p>
                  <p>전체 운영 설정 · {blockStatus(overview.blocked)}</p>
                  <ul>
                    {overview.sites.map((site) => (
                      <li key={site.siteId}>
                        {site.siteId} · {blockStatus(site.blocked)}
                      </li>
                    ))}
                  </ul>
                </>
              )}
              {tab === "작업 기록" && !task && <p>최근 작업 최대 50건</p>}
              {tab === "작업 기록" && task && (
                <>
                  <button onClick={() => setTask(null)}>작업 목록</button>
                  <h3>작업 상세</h3>
                  <dl className={styles.details}>
                    <dt>작업 종류</dt><dd>{task.type ?? task.kind}</dd>
                    <dt>결과</dt><dd>{task.outcome}</dd>
                    <dt>사이트</dt><dd>{task.siteId}</dd>
                    <dt>작업 ID</dt><dd>{task.id}</dd>
                    {task.jobId && <><dt>연결된 작업 ID</dt><dd>{task.jobId}</dd></>}
                    <dt>시각</dt><dd>{task.createdAt ? localTime(task.createdAt) + " KST" : "시각 미기록"}</dd>
                  </dl>
                  <button onClick={() => {
                    setSelection({
                      siteId: task.siteId,
                      target: task.kind === "release" || task.type === "publish" ? "publish" : "ai",
                    });
                    navigate("작업 제어");
                  }}>이 사이트 작업 제어</button>
                </>
              )}
              {tab === "작업 기록" && !task &&
                (tasks.length ? (
                  <ul className={styles.tasks}>
                    {tasks.map((task) => (
                      <li key={task.kind + ":" + task.id}>
                        <strong>
                          {task.type ?? task.kind} · {task.outcome}
                        </strong>
                        <span>
                          {task.siteId} · {task.id}
                        </span>
                        <button onClick={() => setTask(task)}>작업 상세 {task.id}</button>
                        <span>
                          {task.createdAt
                            ? localTime(task.createdAt) + " KST"
                            : "시각 미기록"}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>조회된 작업이 없습니다.</p>
                ))}
              {tab === "방문 및 전환율" && (
                <p>트래픽과 전환율 수집 원천이 연결되면 표시됩니다.</p>
              )}
              {tab === "사용량과 비용" && (
                <p>
                  호출 기록, AI 추정 비용과 AWS 비용 원천이 연결되면 표시됩니다.
                </p>
              )}
              {tab === "작업 제어" && overview && (
                <WorkControls initial={overview} selection={selection} canEdit={operator.role === "admin"} onAccessError={recheckAccess} />
              )}
              {tab === "장애" && (
                <Incidents canEdit={operator.role === "admin"} onAccessError={recheckAccess} />
              )}
              {tab === "고객지원" && support && (
                supportId && operator.role === "admin" ? (
                  <SupportRequest
                    key={supportId}
                    id={supportId}
                    operatorId={operator.userId}
                    onAccessError={recheckAccess}
                    onBack={() => {
                      setSupportId(null);
                      setStatus("loading");
                      setRetry((value) => value + 1);
                    }}
                  />
                ) : <SupportList rows={support} canEdit={operator.role === "admin"} onOpen={setSupportId} />
              )}
            </section>
          )}
        </>
      )}
    </main>
  );
}
