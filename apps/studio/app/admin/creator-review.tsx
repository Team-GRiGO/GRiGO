"use client";

import { useEffect, useState } from "react";
import {
  CreatorStatus,
  VersionFacts,
  VersionPreview,
} from "../marketplace/creator";
import {
  dateLabel,
  itemKinds,
  MarketError,
  marketRequest,
  reportReasons,
  statusLabels,
  type CreatorAppeal,
  type CreatorItem,
  type CreatorReport,
  type CreatorVersion,
} from "../marketplace/market-api";
import formStyles from "../marketplace/creator.module.css";
import styles from "./page.module.css";
import { Card, Grid, Note, Shielded, Table, Top } from "./ui";

const sections = {
  submissions: "버전별 심사",
  reports: "신고",
  appeals: "이의 제기",
};
type Section = keyof typeof sections;
type Row = CreatorItem | CreatorReport | CreatorAppeal;
type Mutation = (path: string, body: object) => Promise<boolean>;
const filters: Record<Section, string[]> = {
  submissions: ["pending", "approved", "rejected", "suspended", "all"],
  reports: ["open", "resolved", "dismissed", "all"],
  appeals: ["open", "upheld", "denied", "all"],
};
const pageSize = 50;
const appealTitle = (row: CreatorAppeal) =>
  row.target === "rejection" ? `v${row.version} 반려` : "배포 중단";
const read = <T,>(path: string, signal?: AbortSignal) =>
  marketRequest<T>(path, undefined, undefined, true, signal);

function ReviewForm({
  item,
  version,
  busy,
  mutate,
}: {
  item: CreatorItem;
  version: CreatorVersion;
  busy: boolean;
  mutate: Mutation;
}) {
  const [decision, setDecision] = useState<"approved" | "rejected" | "">("");
  const [note, setNote] = useState("");
  return (
    <form
      className={formStyles.form}
      onSubmit={(event) => {
        event.preventDefault();
        if (decision)
          void mutate(
            `/submissions/${item.id}/versions/${version.version}/review`,
            { decision, note },
          );
      }}
    >
      <h3 className={formStyles.sectionTitle}>v{version.version} 심사 결과</h3>
      <label>
        결정
        <select
          aria-label="결정"
          required
          value={decision}
          disabled={busy}
          onChange={(event) =>
            setDecision(event.target.value as typeof decision)
          }
        >
          <option value="">심사 결과 선택</option>
          <option value="approved">승인 · 공개</option>
          <option value="rejected">반려</option>
        </select>
      </label>
      <label>
        심사 의견{decision === "rejected" && " (필수)"}
        <textarea
          disabled={busy}
          required={decision === "rejected"}
          maxLength={500}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
      </label>
      {decision && (
        <p className={formStyles.muted}>
          {decision === "approved"
            ? "승인한 버전이 마켓에 공개돼요."
            : "반려 사유가 제작자에게 전달돼요."}
        </p>
      )}
      <button
        type="submit"
        className={styles.primary}
        disabled={busy || !decision}
      >
        {busy ? "처리 중…" : "심사 결과 저장"}
      </button>
    </form>
  );
}

function SubmissionDetail({
  item,
  canEdit,
  busy,
  mutate,
}: {
  item: CreatorItem;
  canEdit: boolean;
  busy: boolean;
  mutate: Mutation;
}) {
  const [version, setVersion] = useState(
    item.versions.find((v) => v.status === "pending")?.version ||
      item.currentVersion,
  );
  const [suspendReason, setSuspendReason] = useState("");
  const chosen = item.versions.find((v) => v.version === version);
  return (
    <div className={formStyles.center}>
      <div className={formStyles.top}>
        <div>
          <h2>{item.title}</h2>
          <p>
            {itemKinds[item.kind]} · {item.author} ·{" "}
            {item.publishedVersion
              ? `공개 버전 v${item.publishedVersion}`
              : "공개 전"}
          </p>
        </div>
        <CreatorStatus value={item.status} />
      </div>
      <div className={formStyles.columns}>
        <div className={formStyles.list}>
          <h3 className={formStyles.sectionTitle}>제출 버전</h3>
          {item.versions.map((v) => (
            <button
              type="button"
              className={formStyles.item}
              key={v.version}
              disabled={busy}
              aria-pressed={version === v.version}
              onClick={() => setVersion(v.version)}
            >
              <div>
                <strong>
                  v{v.version}
                  {item.publishedVersion === v.version && " · 공개 버전"}
                </strong>
                <small>{dateLabel(v.submittedAt)}</small>
              </div>
              <CreatorStatus value={v.status} />
            </button>
          ))}
        </div>
        {chosen && (
          <div className={formStyles.panel}>
            <VersionFacts version={chosen} />
            <VersionPreview version={chosen} />
            {chosen.reviewedAt && (
              <p className={formStyles.muted}>
                심사 일시 {dateLabel(chosen.reviewedAt)}
              </p>
            )}
            {chosen.reviewNote && (
              <p className={formStyles.bodyText}>{chosen.reviewNote}</p>
            )}
            {canEdit &&
              chosen.status === "pending" &&
              item.status !== "suspended" && (
                <ReviewForm
                  key={chosen.version}
                  item={item}
                  version={chosen}
                  busy={busy}
                  mutate={mutate}
                />
              )}
            {item.status === "suspended" && (
              <Note>활성 중단을 해결한 뒤 심사할 수 있어요.</Note>
            )}
          </div>
        )}
      </div>
      {!!item.activeSuspensions?.length && (
        <div className={formStyles.history}>
          <h3 className={formStyles.sectionTitle}>활성 중단 이력</h3>
          {item.activeSuspensions.map((s) => (
            <div key={s.id}>
              <strong>{s.reason}</strong>
              <small>{dateLabel(s.createdAt)}</small>
            </div>
          ))}
        </div>
      )}
      {canEdit && (
        <form
          className={formStyles.form}
          onSubmit={(event) => {
            event.preventDefault();
            void mutate(`/submissions/${item.id}/suspend`, {
              reason: suspendReason,
            }).then((saved) => { if (saved) setSuspendReason(""); });
          }}
        >
          <h3 className={formStyles.sectionTitle}>배포 중단</h3>
          <p className={formStyles.muted}>
            신규 다운로드와 미사용 콘텐츠의 적용을 차단해요. 이미 사용한
            사이트는 유지돼요.
          </p>
          <label>
            중단 사유
            <textarea
              required
              minLength={5}
              maxLength={500}
              disabled={busy}
              value={suspendReason}
              onChange={(event) => setSuspendReason(event.target.value)}
            />
          </label>
          <button className={styles.btn} type="submit" disabled={busy || suspendReason.trim().length < 5}>
            {item.status === "suspended" ? "중단 사유 추가" : "배포 중단"}
          </button>
        </form>
      )}
      <div className={formStyles.history}>
        <h3 className={formStyles.sectionTitle}>신고 이력</h3>
        {!item.reports?.length && <Note>조회된 신고가 없어요.</Note>}
        {item.reports?.map((r) => (
          <div key={r.id}>
            <div className={formStyles.top}>
              <strong>{reportReasons[r.reason]}</strong>
              <CreatorStatus value={r.status} />
            </div>
            <p>{r.detail}</p>
            <small>{dateLabel(r.createdAt)}</small>
            {r.resolutionNote && (
              <p className={formStyles.bodyText}>{r.resolutionNote}</p>
            )}
          </div>
        ))}
      </div>
      <div className={formStyles.history}>
        <h3 className={formStyles.sectionTitle}>이의 제기 이력</h3>
        {!item.appeals.length && <Note>조회된 이의 제기가 없어요.</Note>}
        {item.appeals.map((a) => (
          <div key={a.id}>
            <div className={formStyles.top}>
              <strong>{appealTitle(a)}</strong>
              <CreatorStatus value={a.status} />
            </div>
            <p>{a.reason}</p>
            <small>{dateLabel(a.createdAt)}</small>
            {a.decisionNote && (
              <p className={formStyles.bodyText}>{a.decisionNote}</p>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function ReportDetail({
  report,
  canEdit,
  busy,
  mutate,
  onItem,
}: {
  report: CreatorReport;
  canEdit: boolean;
  busy: boolean;
  mutate: Mutation;
  onItem: (id: string) => void;
}) {
  const [status, setStatus] = useState<"resolved" | "dismissed" | "">("");
  const [note, setNote] = useState("");
  const [suspend, setSuspend] = useState(false);
  const external = report.itemId.startsWith("creator_");
  return (
    <div className={formStyles.center}>
      <div className={formStyles.top}>
        <h2>{reportReasons[report.reason]}</h2>
        <CreatorStatus value={report.status} />
      </div>
      <dl className={formStyles.facts}>
        <dt>상품</dt>
        <dd>{report.itemId}</dd>
        <dt>접수 일시</dt>
        <dd>{dateLabel(report.createdAt)}</dd>
        {report.resolvedAt && (
          <>
            <dt>처리 일시</dt>
            <dd>{dateLabel(report.resolvedAt)}</dd>
          </>
        )}
      </dl>
      {external && (
        <button
          className={styles.btn}
          type="button"
          disabled={busy}
          onClick={() => onItem(report.itemId)}
        >
          작품 상세 보기
        </button>
      )}
      <p className={formStyles.bodyText}>{report.detail}</p>
      {report.resolutionNote && (
        <p className={formStyles.bodyText}>{report.resolutionNote}</p>
      )}
      {canEdit && report.status === "open" && (
        <form
          className={formStyles.form}
          onSubmit={(event) => {
            event.preventDefault();
            if (status)
              void mutate(`/reports/${report.itemId}/${report.id}`, {
                status,
                note,
                suspend: status === "resolved" && suspend,
              });
          }}
        >
          <label>
            처리 결과
            <select
              aria-label="처리 결과"
              required
              value={status}
              disabled={busy}
              onChange={(e) => setStatus(e.target.value as typeof status)}
            >
              <option value="">처리 결과 선택</option>
              <option value="resolved">처리 완료</option>
              <option value="dismissed">기각</option>
            </select>
          </label>
          <label>
            처리 의견
            <textarea
              maxLength={500}
              required={status === "resolved" && suspend}
              minLength={status === "resolved" && suspend ? 5 : undefined}
              value={note}
              disabled={busy}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          {external && status === "resolved" && (
            <label className={formStyles.check}>
              <input
                type="checkbox"
                checked={suspend}
                disabled={busy}
                onChange={(e) => setSuspend(e.target.checked)}
              />
              신규 다운로드도 중단하기
            </label>
          )}
          {status === "resolved" && suspend && (
            <Note>이 처리 의견은 제작자에게 중단 사유로 전달돼요. 신고자의 개인정보나 내부 조사 내용은 입력하지 마세요.</Note>
          )}
          <button
            type="submit"
            className={styles.primary}
            disabled={busy || !status || (status === "resolved" && suspend && note.trim().length < 5)}
          >
            신고 처리 저장
          </button>
        </form>
      )}
    </div>
  );
}

function AppealDetail({
  appeal,
  canEdit,
  busy,
  mutate,
  onItem,
}: {
  appeal: CreatorAppeal;
  canEdit: boolean;
  busy: boolean;
  mutate: Mutation;
  onItem: (id: string) => void;
}) {
  const [decision, setDecision] = useState<"upheld" | "denied" | "">("");
  const [note, setNote] = useState("");
  return (
    <div className={formStyles.center}>
      <div className={formStyles.top}>
        <h2>{appealTitle(appeal)}</h2>
        <CreatorStatus value={appeal.status} />
      </div>
      <dl className={formStyles.facts}>
        <dt>상품</dt>
        <dd>{appeal.itemId}</dd>
        <dt>접수 일시</dt>
        <dd>{dateLabel(appeal.createdAt)}</dd>
        {appeal.suspendId && (
          <>
            <dt>중단 건</dt>
            <dd>{appeal.suspendId}</dd>
          </>
        )}
        {appeal.decidedAt && (
          <>
            <dt>결정 일시</dt>
            <dd>{dateLabel(appeal.decidedAt)}</dd>
          </>
        )}
        {appeal.itemStatus && (
          <>
            <dt>상품 상태</dt>
            <dd>
              <CreatorStatus value={appeal.itemStatus} />
            </dd>
          </>
        )}
      </dl>
      <button
        className={styles.btn}
        type="button"
        disabled={busy}
        onClick={() => onItem(appeal.itemId)}
      >
        작품 상세 보기
      </button>
      <p className={formStyles.bodyText}>{appeal.reason}</p>
      {appeal.decisionNote && (
        <p className={formStyles.bodyText}>{appeal.decisionNote}</p>
      )}
      {appeal.restored && <Note>{appeal.target === "rejection" ? "반려된 버전이 재심사 대기로 돌아갔어요." : appeal.itemStatus === "approved" ? "배포가 복구됐어요." : "중단이 해제됐어요. 작품 상태를 확인해 주세요."}</Note>}
      {canEdit && appeal.status === "open" && (
        <form
          className={formStyles.form}
          onSubmit={(event) => {
            event.preventDefault();
            if (decision)
              void mutate(`/appeals/${appeal.itemId}/${appeal.id}`, {
                decision,
                note,
              });
          }}
        >
          <label>
            결정
            <select
              aria-label="결정"
              required
              value={decision}
              disabled={busy}
              onChange={(e) => setDecision(e.target.value as typeof decision)}
            >
              <option value="">이의 결정 선택</option>
              <option value="upheld">인용</option>
              <option value="denied">기각</option>
            </select>
          </label>
          <label>
            결정 의견
            <textarea
              required
              minLength={2}
              maxLength={500}
              value={note}
              disabled={busy}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          {appeal.target === "suspension" && decision === "upheld" && (
            <Note>
              이 중단 건만 해제해요. 다른 중단이 남아 있다면 배포 중단이
              유지돼요.
            </Note>
          )}
          <button
            type="submit"
            className={styles.primary}
            disabled={busy || !decision}
          >
            이의 제기 결정 저장
          </button>
        </form>
      )}
    </div>
  );
}

export function CreatorReview({
  canEdit,
  onAccessError,
}: {
  canEdit: boolean;
  onAccessError: () => void;
}) {
  const [section, setSection] = useState<Section>("submissions");
  const [filter, setFilter] = useState("pending");
  const [offset, setOffset] = useState(0);
  const [revision, refresh] = useState(0);
  const [rows, setRows] = useState<Row[]>();
  const [selected, setSelected] = useState<Row>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  function fail(error: unknown) {
    if (
      error instanceof MarketError &&
      (error.status === 401 ||
        (error.status === 403 && error.detail !== "SELF_REVIEW_FORBIDDEN"))
    )
      onAccessError();
    else
      setError(
        error instanceof MarketError
          ? error.message
          : "요청을 처리하지 못했어요. 다시 시도해 주세요.",
      );
  }
  useEffect(() => {
    const request = new AbortController();
    setRows(undefined);
    setError("");
    const query = `?limit=${pageSize}&offset=${offset}${filter === "all" ? "" : `&status=${filter}`}`;
    void read<{ items: Row[] }>(
      `/${section}${query}`,
      AbortSignal.any([request.signal, AbortSignal.timeout(10000)]),
    )
      .then((result) => {
        if (!request.signal.aborted) setRows(result.items);
      })
      .catch((error) => {
        if (!request.signal.aborted) fail(error);
      });
    return () => request.abort();
  }, [section, filter, offset, revision]);
  function switchTo(next: Section) {
    setSection(next);
    setFilter(filters[next][0]);
    setOffset(0);
    setSelected(undefined);
    setNotice("");
  }
  async function openItem(id: string) {
    setBusy(true);
    setError("");
    setNotice("");
    setSelected(undefined);
    try {
      setSelected(await read<CreatorItem>(`/submissions/${id}`));
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  }
  const mutate: Mutation = async (path, body) => {
    if (busy || !canEdit) return false;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setSelected(await marketRequest<Row>(path, body, undefined, true));
      setNotice("처리 결과를 저장했어요.");
      refresh((value) => value + 1);
      return true;
    } catch (error) {
      if (
        !path.endsWith("/suspend") ||
        (error instanceof MarketError &&
          (error.status < 500 || error.detail === "OPERATOR_FOUNDER_LINK_REQUIRED"))
      ) fail(error);
      else {
        setSelected(undefined);
        setError("처리 결과를 확인할 수 없어요. 상세 정보를 다시 열어 반영 여부를 확인해 주세요.");
      }
      return false;
    } finally {
      setBusy(false);
    }
  };
  function select(row: Row) {
    setNotice("");
    setError("");
    if ("versions" in row) void openItem(row.id);
    else setSelected(row);
  }
  function showItem(id: string) {
    switchTo("submissions");
    setFilter("all");
    void openItem(id);
  }
  return (
    <>
      <Top
        title="마켓 심사"
        note="외부 제작자 버전 심사·신고·이의 제기"
        onRefresh={() => {
          refresh((value) => value + 1);
          if (selected && "versions" in selected) void openItem(selected.id);
        }}
        disabled={busy}
      />
      {!canEdit && (
        <Shielded>조회 전용 · 심사와 운영 조치가 제한돼요.</Shielded>
      )}
      <Grid>
        <Card title="처리 목록">
          <div className={formStyles.row}>
            {(Object.keys(sections) as Section[]).map((tab) => (
              <button
                type="button"
                key={tab}
                className={`${styles.btn} ${formStyles.tab}`}
                disabled={busy}
                aria-pressed={section === tab}
                onClick={() => switchTo(tab)}
              >
                {sections[tab]}
              </button>
            ))}
          </div>
          <div className={styles.row}>
            <label>
              상태{" "}
              <select
                aria-label="처리 상태"
                className={formStyles.filter}
                value={filter}
                disabled={busy}
                onChange={(event) => {
                  setFilter(event.target.value);
                  setOffset(0);
                  setSelected(undefined);
                  setNotice("");
                }}
              >
                {filters[section].map((value) => (
                  <option value={value} key={value}>
                    {value === "all" ? "전체" : statusLabels[value]}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {error && !selected && (
            <p role="alert" className={formStyles.error}>
              {error}{" "}
              <button
                type="button"
                className={styles.btn}
                disabled={busy}
                onClick={() => refresh((value) => value + 1)}
              >
                다시 조회
              </button>
            </p>
          )}
          {notice && (
            <p role="status" className={formStyles.success}>
              {notice}
            </p>
          )}
          {!rows && !error && <Note>목록을 불러오는 중…</Note>}
          {rows?.length === 0 && <Note>조회된 기록이 없어요.</Note>}
          {!!rows?.length && (
            <Table
              columns={["작품·대상", "종류", "상태", "접수·갱신 일시"]}
              label={sections[section]}
            >
              {rows.map((row) => (
                <tr key={row.id} aria-selected={selected?.id === row.id}>
                  <td>
                    <button
                      type="button"
                      className={styles.open}
                      disabled={busy}
                      onClick={() => select(row)}
                    >
                      {"versions" in row ? row.title : row.itemId}
                    </button>
                  </td>
                  <td>
                    {"versions" in row
                      ? `${itemKinds[row.kind]} · ${row.author}`
                      : "target" in row
                        ? appealTitle(row)
                        : reportReasons[row.reason]}
                  </td>
                  <td>
                    <CreatorStatus
                      value={
                        "versions" in row &&
                        row.status !== "suspended" &&
                        row.versions.some((v) => v.status === "pending")
                          ? "pending"
                          : row.status
                      }
                    />
                  </td>
                  <td>
                    {dateLabel(
                      "versions" in row ? row.updatedAt : row.createdAt,
                    )}
                  </td>
                </tr>
              ))}
            </Table>
          )}
          <div className={styles.row}>
            <button
              type="button"
              className={styles.btn}
              disabled={busy || !offset}
              onClick={() => {
                setOffset((value) => Math.max(0, value - pageSize));
                setSelected(undefined);
              }}
            >
              이전
            </button>
            <span>{Math.floor(offset / pageSize) + 1} 페이지</span>
            <button
              type="button"
              className={styles.btn}
              disabled={busy || rows?.length !== pageSize}
              onClick={() => {
                setOffset((value) => value + pageSize);
                setSelected(undefined);
              }}
            >
              다음
            </button>
          </div>
        </Card>
        {selected && (
          <Card title="상세 정보">
            {error && <p role="alert" className={formStyles.error}>{error}</p>}
            {"versions" in selected ? (
              <SubmissionDetail
                key={selected.id}
                item={selected}
                canEdit={canEdit}
                busy={busy}
                mutate={mutate}
              />
            ) : "target" in selected ? (
              <AppealDetail
                key={selected.id}
                appeal={selected}
                canEdit={canEdit}
                busy={busy}
                mutate={mutate}
                onItem={showItem}
              />
            ) : (
              <ReportDetail
                key={selected.id}
                report={selected}
                canEdit={canEdit}
                busy={busy}
                mutate={mutate}
                onItem={showItem}
              />
            )}
          </Card>
        )}
      </Grid>
    </>
  );
}
