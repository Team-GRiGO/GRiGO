"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { control } from "../api";
import { Logo } from "../logo";
import { checkerPill, Incidents, incidentStatuses, isOpen, returnTabKey, type Feed } from "./incidents";
import {
  adminRequest, controlLabel, isAccessError, localTime, shortTime, Support, WorkControls,
  type Blocks, type ControlChange, type Overview, type SupportRow,
} from "./operations";
import styles from "./page.module.css";
import { Card, Grid, Icon, Kpi, More, NoData, Note, Pair, Pill, Shielded, Table, Top, type IconName, type PillKind } from "./ui";

const menu = [
  { title: "운영 현황", items: [["home", "현황"], ["list", "작업 기록"], ["alert", "장애 관리"]] },
  { title: "서비스 분석", items: [["chart", "방문 및 전환율"], ["coin", "사용량과 비용"]] },
  { title: "운영 관리", items: [["shield", "작업 제어"], ["login", "고객지원"]] },
] as const satisfies { title: string; items: readonly (readonly [IconName, string])[] }[];
type Tab = (typeof menu)[number]["items"][number][1];
const tabs: Tab[] = menu.flatMap((group) => group.items.map(([, name]) => name));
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
type ScreenProps = { canEdit: boolean; onRefresh: () => void };

const taskTypes: Record<string, string> = {
  generate: "페이지 생성", edit: "AI 수정", publish: "게시", job: "AI 작업", release: "게시",
};
// 급한 순서
const urgency: [keyof typeof incidentStatuses, PillKind][] = [
  ["awaiting_approval", "wait"], ["manual", "wait"], ["confirmed", "bad"], ["restoring", "run"], ["checking", "run"],
];
const urgencyKinds = new Map<string, PillKind>(urgency);
const taskLimit = 200;

function kstDay(value: string) {
  return new Date(value).toLocaleDateString("en-CA", { timeZone: "Asia/Seoul" });
}

function LookupFailed() {
  return <Pill kind="bad">조회 실패</Pill>;
}

function Outcome({ value }: { value: string }) {
  if (value === "succeeded" || value === "live") return <Pill kind="ok">완료</Pill>;
  if (["running", "pending", "queued"].includes(value)) return <Pill kind="run">진행 중</Pill>;
  return <Pill kind="bad">{value}</Pill>;
}

function ReadOnly({ canEdit }: { canEdit: boolean }) {
  return canEdit ? null : <Shielded>조회 전용 · 운영 조치와 변경이 제한돼요.</Shielded>;
}

function StatusView({
  overview, tasks, support, changes, feed, onOpen, canEdit, onRefresh,
}: ScreenProps & {
  overview: Overview;
  tasks: Task[] | null;
  support: SupportRow[] | null;
  changes: ControlChange[] | null;
  feed: Feed | null;
  onOpen: (tab: Tab) => void;
}) {
  const incidents = feed?.incidents.filter(isOpen);
  const checker = feed && checkerPill(feed);
  const urgent = urgency.find(([status]) => incidents?.some((incident) => incident.status === status));
  const today = tasks?.filter((task) => task.createdAt && kstDay(task.createdAt) === kstDay(overview.asOf));
  const jobs = today?.filter((task) => task.kind === "job").length;
  const state = !incidents ? <LookupFailed />
    : incidents.length ? <><Pill kind={urgent?.[1] ?? "bad"}>장애 {incidents.length}건</Pill>{checker}</>
      : checker ?? <Pill kind="ok">감지된 장애 없음</Pill>;
  return (
    <>
      <Top title="현황" note={localTime(overview.asOf) + " 조회 · KST"} state={state} onRefresh={onRefresh} />
      <ReadOnly canEdit={canEdit} />
      <Grid columns="4">
        <Kpi icon="alert" label="진행 중 장애" value={incidents?.length || (incidents && !checker ? 0 : null)} unit="건" onClick={() => onOpen("장애 관리")}
          sub={!incidents ? <LookupFailed /> : urgent ? <><Pill kind={urgent[1]}>{incidentStatuses[urgent[0]]}</Pill>{checker}</>
            : checker ?? <Pill kind="ok">없음</Pill>} />
        <Kpi icon="bolt" label="오늘 AI 작업" value={jobs === undefined ? null : jobs + (today?.length === taskLimit ? "+" : "")} unit="건"
          onClick={() => onOpen("작업 기록")} sub={tasks ? "호출 수 수집 전" : <LookupFailed />} />
        <Kpi icon="coin" label="AI 추정 비용" value={null} sub={<NoData />} onClick={() => onOpen("사용량과 비용")} />
        <Kpi icon="users" label="지원 요청" value={support ? support.filter((row) => row.status !== "resolved").length : null} unit="건"
          onClick={() => onOpen("고객지원")} sub={support ? "처리 대기 · 진행 중" : <LookupFailed />} />
      </Grid>
      <Grid columns="21">
        <Card title="API 요청" note="서버에 도달한 서비스별 요청">
          <div className={styles.empty}><NoData /><p>요청 수를 아직 모으지 않아요.</p></div>
        </Card>
        <Card title="구성요소 상태" note={"이번 조회 응답 기준 · " + localTime(overview.asOf)}>
          <Pair name="관리 API"><Pill kind="ok">정상</Pill></Pair>
          <Pair name="공개 API"><NoData /></Pair>
          <Pair name="운영자 인증"><Pill kind="ok">정상</Pill></Pair>
          <Pair name="공개 태스크"><NoData /></Pair>
          <Pair name="주 DB"><Pill kind="ok">정상</Pill></Pair>
          <Pair name="AI 작업자"><NoData /></Pair>
          <Pair name="공개 사이트 점검">{!feed ? <LookupFailed /> : checker ?? <Pill kind="ok">정상</Pill>}</Pair>
          {(["ai", "publish"] as const).map((target) => {
            const name = target === "ai" ? "AI 생성" : "게시";
            if (overview.blocked[target]) return <Pair key={target} name={name}><Pill kind="off">중지</Pill></Pair>;
            return overview.sites.filter((site) => site.blocked[target]).map(({ siteId }) => (
              <Pair key={target + siteId} name={name + " · " + siteId}><Pill kind="off">중지</Pill></Pair>
            ));
          })}
          {incidents?.map((incident) => (
            <Pair key={incident.id} name={incident.siteId}>
              <Pill kind={urgencyKinds.get(incident.status) ?? "bad"}>{incidentStatuses[incident.status]}</Pill>
            </Pair>
          ))}
        </Card>
      </Grid>
      <Grid columns="11">
        <Card title="서비스별 요청" note="요청 수를 아직 모으지 않아요.">
          <Pair name="관리 API"><NoData /></Pair>
          <Pair name="공개 API"><NoData /></Pair>
          <Pair name="로그인"><NoData /></Pair>
        </Card>
        <Card title="최근 조치" note="최근 3건 · KST">
          {!changes ? <Pair name="조치 기록"><LookupFailed /></Pair>
            : changes.length ? changes.map((change, index) => (
              <Pair key={change.at + index} name={controlLabel(change)}>{localTime(change.at)}</Pair>
            )) : <Note>아직 실행한 조치가 없어요.</Note>}
        </Card>
      </Grid>
    </>
  );
}

function TaskView({
  tasks, onControl, canEdit, onRefresh,
}: ScreenProps & { tasks: Task[]; onControl: (task: Task) => void }) {
  const [selected, setSelected] = useState<Task | null>(null);
  const detail = useRef<HTMLElement>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (selected) detail.current?.focus();
  }, [selected]);
  return (
    <>
      <Top title="작업 기록" note="AI 작업과 게시 결과 · KST" state={<Pill kind="ok">정상</Pill>} onRefresh={onRefresh} />
      <ReadOnly canEdit={canEdit} />
      <Grid>
        <Card title="작업" note="최근 50건 · KST 기준">
          {tasks.length ? (
            <Table label="작업 목록" columns={["사이트", "작업", "종류", "시작", "결과·오류 코드", "호출", "입력 / 출력"]}>
              {tasks.map((task) => (
                <tr key={task.kind + ":" + task.id} aria-selected={task === selected}>
                  <td><span className={styles.id} title={task.siteId}>{task.siteId}</span></td>
                  <td>
                    <button type="button" className={styles.open} aria-label={"작업 상세 " + task.id} aria-expanded={task === selected}
                      onClick={(event) => {
                        opener.current = event.currentTarget;
                        setSelected(task === selected ? null : task);
                      }}>
                      <span className={styles.id} title={task.id}>{task.id}</span>
                    </button>
                  </td>
                  <td>{taskTypes[task.type ?? task.kind] ?? task.type ?? task.kind}</td>
                  <td>{task.createdAt ? shortTime(task.createdAt) : "시각 미기록"}</td>
                  <td><Outcome value={task.outcome} /></td>
                  <td>–</td>
                  <td>–</td>
                </tr>
              ))}
            </Table>
          ) : <Note>조회된 작업이 없어요.</Note>}
          {selected && (
            <section ref={detail} className={styles.detail} aria-label="작업 상세" tabIndex={-1}>
              <h4>작업 상세</h4>
              <dl className={styles.facts}>
                <div><dt>결과</dt><dd><Outcome value={selected.outcome} /></dd></div>
                <div><dt>종류</dt><dd>{taskTypes[selected.type ?? selected.kind] ?? selected.type ?? selected.kind}</dd></div>
                <div><dt>사이트</dt><dd>{selected.siteId}</dd></div>
                <div><dt>작업 ID</dt><dd>{selected.id}</dd></div>
                {selected.jobId && <div><dt>연결된 작업 ID</dt><dd>{selected.jobId}</dd></div>}
                <div><dt>시작</dt><dd>{selected.createdAt ? localTime(selected.createdAt) + " KST" : "시각 미기록"}</dd></div>
              </dl>
              <div className={styles.row}>
                <button type="button" className={styles.btn} onClick={() => onControl(selected)}>이 사이트 작업 제어</button>
                <button type="button" className={styles.btn} onClick={() => {
                  setSelected(null);
                  opener.current?.focus();
                }}>닫기</button>
              </div>
            </section>
          )}
          <Note>호출 수와 토큰은 아직 모으지 않아요.</Note>
          <Shielded>계정 정보와 요청·응답 원문은 표시하지 않아요.</Shielded>
        </Card>
      </Grid>
    </>
  );
}

function VisitView({ canEdit, onRefresh }: ScreenProps) {
  return (
    <>
      <Top title="방문 및 전환율" note="방문과 로그인 기록을 아직 모으지 않아요." state={<Pill kind="off">원천 연결 전</Pill>} onRefresh={onRefresh} />
      <ReadOnly canEdit={canEdit} />
      <Grid columns="4">
        <Kpi icon="home" label="랜딩 조회" value={null} sub={<NoData />} />
        <Kpi icon="login" label="로그인 시작" value={null} sub={<NoData />} />
        <Kpi icon="ok" label="로그인 완료율" value={null} sub={<NoData />} />
        <Kpi icon="bolt" label="첫 생성 전환율" value={null} sub={<NoData />} />
      </Grid>
      <Grid columns="21">
        <Card title="랜딩 조회" note="최근 30일">
          <div className={styles.empty}><NoData /><p>랜딩 조회 수를 아직 모으지 않아요.</p></div>
        </Card>
        <Card title="첫 생성 관찰" note="최초 적격 로그인 기준">
          <Pair name="최초 적격 계정"><NoData /></Pair>
          <Pair name="168시간 내 접수"><NoData /></Pair>
          <Pair name="관찰 중"><NoData /></Pair>
          <Pair name="기존 이력 미확인"><NoData /></Pair>
        </Card>
      </Grid>
      <Grid>
        <Card title="집계 기준" note="한국 시간 시작 포함 · 종료 제외">
          <Note>수집을 시작하면 이 기준으로 집계해요.</Note>
          <More summary="로그인과 첫 생성 계산식">
            <Note>로그인 성공 시도 ÷ 랜딩 로그인 시작 시도. 중복 콜백은 제외하고 재시도는 새 시도로 세요. 기간 뒤 성공도 시작일에 반영해요.</Note>
            <Note>첫 생성은 권한이 있고 접수 이력이 없는 계정의 최초 적격 로그인 후 168시간 이내 접수 비율이에요. 재로그인으로 기간은 늘어나지 않아요.</Note>
          </More>
          <Note>캐시를 포함한 정상 랜딩 문서 조회만 집계해요. 창업자 사이트·정적 파일·상태 검사·내부 시험은 제외해요.</Note>
        </Card>
      </Grid>
    </>
  );
}

function CostView({ canEdit, onRefresh }: ScreenProps) {
  return (
    <>
      <Top title="사용량과 비용" note="호출 기록과 비용을 아직 모으지 않아요." state={<Pill kind="off">원천 연결 전</Pill>} onRefresh={onRefresh} />
      <ReadOnly canEdit={canEdit} />
      <Grid columns="11">
        <Card title="AI 추정 비용" note="확인된 토큰 기준">
          <Pair name="확인분"><NoData /></Pair>
          <Pair name="미산정"><NoData /></Pair>
          <Pair name="확인된 토큰"><NoData /></Pair>
        </Card>
        <Card title="AWS 귀속 비용" note="GRiGO 태그 기준">
          <Pair name="직접 귀속"><NoData /></Pair>
          <Pair name="공유 전체"><NoData /></Pair>
          <Pair name="태그 누락"><NoData /></Pair>
        </Card>
      </Grid>
      <Grid>
        <Card title="작업별 사용량" note="캐시 읽기는 입력에 포함돼요.">
          <div className={styles.empty}><NoData /><p>작업별 호출 수와 토큰을 아직 모으지 않아요.</p></div>
        </Card>
      </Grid>
    </>
  );
}

function LoginCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className={styles.login}>
      <section className={styles.loginCard}>
        <div className={styles.brand}><Logo /><small>운영자</small></div>
        <h1>{title}</h1>
        {children}
      </section>
    </main>
  );
}

export default function AdminPage() {
  const [tab, setTab] = useState<Tab>("현황");
  const [status, setStatus] = useState<Status>("loading");
  const [operator, setOperator] = useState<Operator | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [support, setSupport] = useState<SupportRow[] | null>(null);
  const [changes, setChanges] = useState<ControlChange[] | null>(null);
  const [feed, setFeed] = useState<Feed | null>(null);
  const [openCount, setOpenCount] = useState(0);
  const [countFailed, setCountFailed] = useState(false);
  const [selection, setSelection] = useState<{ siteId: string; target: keyof Blocks } | null>(null);
  const [accessChanged, setAccessChanged] = useState(false);
  const [loginResult, setLoginResult] = useState<string | null>(null);
  const [expired, setExpired] = useState(false);
  const [retry, setRetry] = useState(0);
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const signedIn = useRef(false);

  // null이면 조회 실패. 마지막으로 확인한 수는 남긴다.
  const updateOpenCount = useCallback((count: number | null) => {
    setCountFailed(count === null);
    if (count !== null) setOpenCount(count);
  }, []);

  const reload = useCallback(() => {
    setAccessChanged(false);
    setStatus("loading");
    setRetry((value) => value + 1);
  }, []);

  const recheckAccess = useCallback(() => {
    reload();
    setAccessChanged(true);
  }, [reload]);

  function navigate(item: Tab) {
    setMenuOpen(false);
    window.scrollTo(0, 0);
    if (item === tab) return;
    setStatus("loading");
    setTab(item);
    setAccessChanged(false);
    setLoginResult(null);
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
    const options = { signal: request.signal };
    // 보조 조회는 실패해도 화면을 막지 않는다. 권한 오류만 넘긴다.
    function optional<T>(path: string) {
      return adminRequest<T>(path, options).catch((error) => {
        if (isAccessError(error)) throw error;
        return null;
      });
    }
    async function load() {
      setStatus("loading");
      setOverview(null);
      setTasks(null);
      setSupport(null);
      setChanges(null);
      setFeed(null);
      try {
        const current = await adminRequest<Operator>("me", options);
        if (request.signal.aborted) return;
        signedIn.current = true;
        setOperator(current);
        const home = tab === "현황";
        const [summary, rows, requests, recent, incidents] = await Promise.all([
          home || tab === "작업 제어" ? adminRequest<Overview>("overview", options) : null,
          home ? optional<Task[]>("tasks?limit=" + taskLimit)
            : tab === "작업 기록" ? adminRequest<Task[]>("tasks", options) : null,
          home ? optional<SupportRow[]>("support/requests")
            : tab === "고객지원" ? adminRequest<SupportRow[]>("support/requests", options) : null,
          home ? optional<ControlChange[]>("controls?limit=3") : null,
          tab === "장애 관리" ? null : optional<Feed>("incidents"),
        ]);
        if (request.signal.aborted) return;
        setOverview(summary);
        setTasks(rows);
        setSupport(requests);
        setChanges(recent);
        setFeed(incidents);
        if (tab !== "장애 관리") updateOpenCount(incidents?.incidents.filter(isOpen).length ?? null);
        setStatus("ready");
      } catch (error) {
        if (request.signal.aborted) return;
        if (isAccessError(error)) setOperator(null);
        if (error === 401) setExpired(signedIn.current);
        setStatus(
          error === 401 ? "login" : error === 403 ? "forbidden" : "error",
        );
      }
    }
    void load();
    return () => request.abort();
  }, [tab, retry, updateOpenCount]);

  async function logout() {
    setSigningOut(true);
    setLogoutError(false);
    try {
      await adminRequest("logout", { method: "POST" });
      signedIn.current = false;
      setExpired(false);
      setLoginResult(null);
      setMenuOpen(false);
      setOperator(null);
      setOverview(null);
      setTasks(null);
      setSupport(null);
      setChanges(null);
      setFeed(null);
      setStatus("login");
    } catch {
      setLogoutError(true);
    } finally {
      setSigningOut(false);
    }
  }

  if (!operator) {
    if (status === "login") {
      const failed = !expired && loginResult === "failed";
      const denied = !expired && loginResult === "denied";
      return (
        <LoginCard title={expired ? "세션 만료" : failed ? "로그인 실패" : denied ? "접근 권한 없음" : "운영자 로그인"}>
          {expired && <p>로그인 시간이 끝났어요. 다시 로그인해 주세요.</p>}
          {failed && <p className={styles.error} role="alert">인증을 완료하지 못했어요. 다시 로그인해 주세요.</p>}
          {denied && <p className={styles.error} role="alert">이 계정에는 운영자 접근 권한이 없어요.</p>}
          {!expired && !failed && !denied && <p>지정된 운영자 계정으로 로그인해 주세요.</p>}
          <a className={styles.primary} href={control() + "/v1/admin/cognito/start"}>로그인하기</a>
          <button type="button" className={styles.btn} disabled={signingOut} onClick={reload}>접근 다시 확인</button>
          <More summary="처음 로그인해요">
            <p>Cognito 로그인 화면에서 임시 비밀번호를 변경하고 인증 앱을 등록한 뒤, 앱에 표시된 6자리 코드를 입력해 주세요.</p>
            <p>본인 확인을 마친 뒤에도 운영 화면을 이용하려면 운영자 접근 권한이 필요해요.</p>
          </More>
          <More summary="인증 앱을 잃어버렸어요">
            <p>계정에 접속할 수 없거나 인증 기기를 잃어버렸다면 지정 관리자에게 문의해 주세요.</p>
          </More>
        </LoginCard>
      );
    }
    if (status === "forbidden") {
      return (
        <LoginCard title="접근 권한 없음">
          <p className={styles.error} role="alert">지정된 운영자 계정만 접근할 수 있어요.</p>
          <button type="button" className={styles.btn} onClick={reload}>접근 다시 확인</button>
        </LoginCard>
      );
    }
    return (
      <LoginCard title="운영자 뷰">
        {status === "error" ? (
          <>
            <p className={styles.error} role="alert">운영 정보를 불러오지 못했어요.</p>
            <button type="button" className={styles.btn} onClick={reload}>다시 시도</button>
          </>
        ) : <p role="status">운영자 접근을 확인하고 있어요.</p>}
      </LoginCard>
    );
  }

  const canEdit = operator.role === "admin";
  const screen = { canEdit, onRefresh: reload };
  return (
    <div className={styles.app}>
      <aside className={styles.side + (menuOpen ? " " + styles.sideOpen : "")}>
        <div className={styles.brand}>
          <Logo />
          <small>운영자</small>
          <button type="button" className={styles.btn + " " + styles.toggle} aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)}>메뉴</button>
        </div>
        <nav className={styles.menu} aria-label="운영 메뉴">
          {menu.map((group) => [
            <h2 key={group.title}>{group.title}</h2>,
            ...group.items.map(([icon, name]) => (
              <button key={name} type="button" className={styles.navItem} aria-current={tab === name ? "page" : undefined} disabled={signingOut}
                onClick={() => {
                  if (name !== tab) setSelection(null);
                  navigate(name);
                }}>
                <Icon name={icon} />{name}
                {name === "장애 관리" && (countFailed
                  ? <>{" "}<em aria-label={"장애 수 조회 실패" + (openCount > 0 ? ", 마지막 확인 " + openCount + "건" : "")}>{openCount > 0 ? openCount + "?" : "–"}</em></>
                  : openCount > 0 && <>{" "}<em aria-label={"진행 중 " + openCount + "건"}>{openCount}</em></>)}
              </button>
            )),
          ])}
        </nav>
        <div className={styles.me}>
          <span aria-hidden="true">G</span>
          <div><b>GRiGO</b><small>{canEdit ? "운영자" : "조회 전용"}</small></div>
          <button type="button" className={styles.iconButton} aria-label="로그아웃" disabled={signingOut || status === "loading"} onClick={logout}>
            <Icon name="logout" />
          </button>
        </div>
      </aside>
      <main className={styles.main} inert={signingOut}>
        {logoutError && <p className={styles.error} role="alert">로그아웃하지 못했어요. 다시 시도해 주세요.</p>}
        {loginResult === "failed" && <p className={styles.error} role="alert">인증 앱 확인을 완료하지 못했어요. 기존 로그인은 유지돼요. 다시 확인해 주세요.</p>}
        {loginResult === "denied" && <p className={styles.error} role="alert">방금 인증한 계정에는 운영자 접근 권한이 없어요. 기존 로그인은 유지돼요.</p>}
        {status === "ready" && accessChanged && (
          <p className={styles.error} role="alert">변경 권한을 다시 확인했어요. 현재 역할을 확인해 주세요.</p>
        )}
        {status !== "ready" && (
          <>
            <Top title={tab} note="한국 시간 기준" disabled={status === "loading" || signingOut} onRefresh={reload} />
            {status === "loading" ? <p className={styles.notice} role="status">불러오고 있어요.</p> : (
              <>
                <p className={styles.error} role="alert">운영 정보를 불러오지 못했어요.</p>
                <div className={styles.row}>
                  <button type="button" className={styles.btn} disabled={signingOut} onClick={reload}>다시 시도</button>
                </div>
              </>
            )}
          </>
        )}
        {status === "ready" && (
          <>
            {tab === "현황" && overview && (
              <StatusView {...screen} overview={overview} tasks={tasks} support={support} changes={changes} feed={feed} onOpen={navigate} />
            )}
            {tab === "작업 기록" && tasks && (
              <TaskView {...screen} tasks={tasks} onControl={(task) => {
                setSelection({
                  siteId: task.siteId,
                  target: task.kind === "release" || task.type === "publish" ? "publish" : "ai",
                });
                navigate("작업 제어");
              }} />
            )}
            {tab === "장애 관리" && <Incidents canEdit={canEdit} onAccessError={recheckAccess} onOpenCount={updateOpenCount} />}
            {tab === "방문 및 전환율" && <VisitView {...screen} />}
            {tab === "사용량과 비용" && <CostView {...screen} />}
            {tab === "작업 제어" && overview && (
              <WorkControls initial={overview} selection={selection} canEdit={canEdit} onAccessError={recheckAccess} />
            )}
            {tab === "고객지원" && support && (
              <Support rows={support} canEdit={canEdit} operatorId={operator.userId} onRefresh={reload} onAccessError={recheckAccess} />
            )}
          </>
        )}
      </main>
    </div>
  );
}
