"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Landing, type Spec } from "@grigo/renderer";
import { loadDraft, ownedSites, type Founder, type Workspace } from "../api";
import {
  dateLabel,
  itemKinds,
  licenses,
  MarketError,
  marketRequest,
  reportReasons,
  statusLabels,
  submitOnce,
  type CreatorAppeal,
  type CreatorItem,
  type CreatorVersion,
  type ItemKind,
  type ReportReason,
  type SubmissionFields,
  type Suspension,
} from "./market-api";
import styles from "./creator.module.css";

const root = "/creator/submissions";
const errorMessage = (error: unknown) =>
  error instanceof MarketError
    ? error.message
    : "요청을 완료하지 못했어요. 다시 시도해 주세요.";
export function CreatorStatus({ value }: { value: string }) {
  return (
    <span className={styles.badge} data-status={value}>
      {statusLabels[value] || value}
    </span>
  );
}

export function VersionPreview({ version }: { version: SubmissionFields }) {
  return version.spec ? (
    <>
      <div className={styles.preview} aria-label="템플릿 미리보기">
        <div inert>
          <Landing spec={version.spec} />
        </div>
      </div>
      {version.spec.form && (
        <div className={styles.history}>
          <h3 className={styles.sectionTitle}>
            신청 기능 · {version.spec.form.title}
          </h3>
          <p className={styles.muted}>{version.spec.form.purpose}</p>
          <dl className={styles.facts}>
            <dt>제출 버튼</dt><dd>{version.spec.form.submitLabel}</dd>
            <dt>완료 안내</dt><dd>{version.spec.form.doneMessage}</dd>
          </dl>
          {version.spec.form.fields.map((field) => (
            <div key={field.id}>
              <strong>
                {field.label}
                {field.required ? " · 필수" : " · 선택"}
              </strong>
              {field.options?.length && <p>{field.options.join(", ")}</p>}
            </div>
          ))}
        </div>
      )}
    </>
  ) : (
    <p className={styles.bodyText}>
      {version.content || "내용을 불러오지 못했어요."}
    </p>
  );
}

export function VersionFacts({ version }: { version: SubmissionFields }) {
  return (
    <dl className={styles.facts}>
      <dt>제목</dt>
      <dd>{version.title}</dd>
      <dt>설명</dt>
      <dd>{version.description}</dd>
      <dt>출처</dt>
      <dd>{version.source}</dd>
      <dt>사용 범위</dt>
      <dd>{version.license}</dd>
      <dt>가격</dt>
      <dd>{version.price ? `${version.price} 크레딧` : "무료"}</dd>
    </dl>
  );
}

function DraftPicker({
  spec,
  onChoose,
  onLoading,
}: {
  spec?: Spec | null;
  onChoose: (spec: Spec | null) => void;
  onLoading: (loading: boolean) => void;
}) {
  const [sites, setSites] = useState<Workspace[]>();
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function load() {
    setError("");
    try {
      setSites(await ownedSites());
    } catch {
      setError("내 사이트를 불러오지 못했어요. 다시 시도해 주세요.");
    }
  }
  useEffect(() => {
    void load();
  }, []);
  async function choose(siteId: string) {
    setSelected(siteId);
    setError("");
    if (!siteId) return;
    setBusy(true);
    onLoading(true);
    try {
      const draft = await loadDraft(siteId.replace(/^founder-/, ""));
      if (draft.spec.schemaVersion !== 1 || draft.spec.links != null)
        throw new Error(
          "이 초안은 현재 마켓 템플릿 제출 형식을 지원하지 않아요. 기본 블록으로 만든 페이지를 선택해 주세요.",
        );
      onChoose(draft.spec);
    } catch (error) {
      setSelected("");
      setError(
        error instanceof Error && error.message.startsWith("이 초안은")
          ? error.message
          : "저장된 초안을 불러오지 못했어요. 사이트를 저장한 뒤 다시 시도해 주세요.",
      );
    } finally {
      setBusy(false);
      onLoading(false);
    }
  }
  return (
    <div className={styles.form}>
      <label>
        내 사이트 초안
        <select
          aria-label="내 사이트 초안"
          value={selected}
          disabled={busy || !sites}
          onChange={(event) => void choose(event.target.value)}
        >
          <option value="">{spec ? "다른 초안 선택" : "사이트 선택"}</option>
          {sites?.map((site) => (
            <option key={site.siteId} value={site.siteId}>
              {site.name}
            </option>
          ))}
        </select>
      </label>
      <p className={styles.muted}>
        저장된 기본 블록 페이지를 복사해 제출해요. 연결 페이지와 사용자 업로드
        파일은 현재 지원하지 않아요.
      </p>
      {sites?.length === 0 && (
        <p className={styles.muted}>먼저 사이트를 만들고 저장해 주세요.</p>
      )}
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      {!sites && error && (
        <button type="button" className="g-btn" onClick={() => void load()}>
          다시 시도
        </button>
      )}
      {busy && <p role="status">초안을 확인하고 있어요…</p>}
      {spec && (
        <VersionPreview
          version={{
            title: "",
            description: "",
            source: "",
            license: "",
            price: 0,
            spec,
          }}
        />
      )}
    </div>
  );
}

function SubmissionForm({
  founder,
  item,
  version,
  onDone,
  onCancel,
}: {
  founder: Founder;
  item?: CreatorItem;
  version?: CreatorVersion;
  onDone: (item: CreatorItem) => void;
  onCancel: () => void;
}) {
  const [kind, setKind] = useState<ItemKind>(item?.kind || "template");
  const [author, setAuthor] = useState(item?.author || "");
  const [fields, setFields] = useState<SubmissionFields>({
    title: version?.title || "",
    description: version?.description || "",
    source: version?.source || "",
    license: version?.license || "",
    price: version?.price || 0,
    spec: version?.spec,
    content: version?.content,
  });
  const [busy, setBusy] = useState(false);
  const [draftLoading, setDraftLoading] = useState(false);
  const [error, setError] = useState("");
  const change = <K extends keyof SubmissionFields>(
    key: K,
    value: SubmissionFields[K],
  ) => setFields((before) => ({ ...before, [key]: value }));
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || draftLoading) return;
    const { spec, content, ...metadata } = fields;
    if (kind === "template" && !spec)
      return setError("제출할 사이트 초안을 선택해 주세요.");
    if (kind !== "template" && !content?.trim())
      return setError("콘텐츠 본문을 입력해 주세요.");
    const payload = {
      ...metadata,
      ...(item ? {} : { kind, author }),
      ...(kind === "template" ? { spec } : { content }),
    };
    setBusy(true);
    setError("");
    try {
      onDone(
        await submitOnce<CreatorItem>(
          founder.userId,
          item ? `${root}/${item.id}/versions` : root,
          payload,
        ),
      );
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className={styles.panel}>
      <div className={styles.top}>
        <h2>{item ? "새 버전 제출" : "새 콘텐츠 제출"}</h2>
        <button
          type="button"
          className="g-btn"
          disabled={busy}
          onClick={onCancel}
        >
          취소
        </button>
      </div>
      <form className={styles.form} onSubmit={submit}>
        <fieldset
          disabled={busy || draftLoading}
          className={`${styles.form} ${styles.fieldset}`}
        >
          <div className={styles.formPair}>
            <label>
              콘텐츠 유형
              <select
                aria-label="콘텐츠 유형"
                value={kind}
                disabled={!!item}
                onChange={(e) => setKind(e.target.value as ItemKind)}
              >
                {Object.entries(itemKinds).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              제작자 이름
              <input
                required
                maxLength={40}
                disabled={!!item}
                value={author}
                placeholder="마켓에 표시할 이름"
                onChange={(e) => setAuthor(e.target.value)}
              />
            </label>
          </div>
          <div className={`${styles.formPair} ${styles.titlePrice}`}>
            <label>
              제목
              <input
                required
                minLength={2}
                maxLength={80}
                value={fields.title}
                onChange={(e) => change("title", e.target.value)}
              />
            </label>
            <label>
              가격 (무상 크레딧)
              <input
                type="number"
                required
                min={0}
                max={100}
                step={1}
                value={fields.price}
                onChange={(e) => change("price", Number(e.target.value))}
              />
            </label>
          </div>
          <label>
            소개
            <textarea
              required
              minLength={5}
              maxLength={300}
              rows={3}
              value={fields.description}
              onChange={(e) => change("description", e.target.value)}
            />
          </label>
          <div className={styles.formPair}>
            <label>
              출처
              <input
                required
                minLength={2}
                maxLength={200}
                value={fields.source}
                placeholder="직접 제작 또는 원본 출처"
                onChange={(e) => change("source", e.target.value)}
              />
            </label>
            <label>
              사용 범위
              <select
                aria-label="사용 범위"
                required
                value={fields.license}
                onChange={(e) => change("license", e.target.value)}
              >
                <option value="">사용 범위 선택</option>
                {licenses.map((license) => (
                  <option key={license}>{license}</option>
                ))}
              </select>
            </label>
          </div>
          {kind === "template" ? (
            <DraftPicker
              spec={fields.spec}
              onChoose={(spec) => change("spec", spec)}
              onLoading={setDraftLoading}
            />
          ) : (
            <label>
              {kind === "article" ? "글 본문" : "프롬프트 본문"}
              <textarea
                required
                maxLength={5000}
                rows={7}
                value={fields.content || ""}
                onChange={(e) => change("content", e.target.value)}
              />
            </label>
          )}
          {kind === "prompt" && (
            <p className={styles.muted}>
              사용자가 채울 부분은 {"{서비스 이름}"}처럼 중괄호로 표시해 주세요.
            </p>
          )}
          <p className={styles.muted}>
            제출한 콘텐츠는 심사를 거쳐 공개돼요. 사용할 권리가 있는 콘텐츠만
            제출해 주세요.
          </p>
          {error && (
            <p role="alert" className={styles.error}>
              {error}
            </p>
          )}
          <button
            className={`g-btn g-btn--primary g-btn--lg ${styles.submit}`}
            type="submit"
          >
            {busy ? "제출 중…" : "심사 요청하기"}
          </button>
        </fieldset>
      </form>
    </section>
  );
}

function AppealForm({
  item,
  target,
  onDone,
  onCancel,
}: {
  item: CreatorItem;
  target: { version?: number; suspendId?: string };
  onDone: (appeal: CreatorAppeal) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      onDone(
        await marketRequest<CreatorAppeal>(`${root}/${item.id}/appeals`, {
          ...target,
          reason,
        }),
      );
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className={styles.form} onSubmit={submit}>
      <label>
        이의 제기 사유
        <textarea
          required
          minLength={5}
          maxLength={1000}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      </label>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <div className={styles.row}>
        <button type="submit" className="g-btn g-btn--primary" disabled={busy}>
          {busy ? "접수 중…" : "이의 제기 접수"}
        </button>
        <button
          type="button"
          className="g-btn"
          disabled={busy}
          onClick={onCancel}
        >
          취소
        </button>
      </div>
    </form>
  );
}

export function CreatorCenter({ founder }: { founder: Founder }) {
  const [items, setItems] = useState<CreatorItem[]>();
  const [selected, setSelected] = useState<CreatorItem>();
  const [version, setVersion] = useState<number>();
  const [form, setForm] = useState<"new" | "version">();
  const [appeal, setAppeal] = useState<{
    version?: number;
    suspendId?: string;
  }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function load() {
    setItems(
      (await marketRequest<{ items: CreatorItem[] }>(root + "?limit=50")).items,
    );
  }
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void run(load);
  }, []);
  function open(item: CreatorItem) {
    void run(async () => {
      const detail = await marketRequest<CreatorItem>(`${root}/${item.id}`);
      setSelected(detail);
      setVersion(detail.currentVersion);
      setAppeal(undefined);
      setNotice("");
    });
  }
  function done(item: CreatorItem) {
    setSelected(item);
    setVersion(item.currentVersion);
    setForm(undefined);
    setNotice("심사를 요청했어요. 결과는 이곳에서 확인할 수 있어요.");
    void run(load);
  }
  const chosen = selected?.versions.find((item) => item.version === version);
  const suspensions: Suspension[] =
    selected?.activeSuspensions ||
    (selected?.suspendId && selected.status === "suspended"
      ? [
          {
            id: selected.suspendId,
            reason: selected.suspendReason || "",
            createdAt: selected.updatedAt,
          },
        ]
      : []);
  const openAppeal = (target: { version?: number; suspendId?: string }) =>
    selected?.appeals.some(
      (item) =>
        item.status === "open" &&
        (target.version
          ? item.version === target.version
          : item.suspendId === target.suspendId),
    );
  return (
    <div className={styles.center}>
      <div className={styles.top}>
        <div>
          <h2>제작자 센터</h2>
          <p>콘텐츠를 제출하고 심사·배포 상태를 확인하세요.</p>
        </div>
        {!form && !selected && (
          <button
            type="button"
            className="g-btn g-btn--primary g-btn--lg"
            disabled={busy}
            onClick={() => {
              setForm("new");
              setNotice("");
            }}
          >
            새 콘텐츠 제출
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className={styles.error}>
          {error}{" "}
          <button
            type="button"
            className="g-btn"
            disabled={busy}
            onClick={() => void run(load)}
          >
            다시 조회
          </button>
        </p>
      )}
      {notice && (
        <p role="status" className={styles.success}>
          {notice}
        </p>
      )}
      {form ? (
        <SubmissionForm
          key={form + (selected?.id || "")}
          founder={founder}
          item={form === "version" ? selected : undefined}
          version={form === "version" ? chosen : undefined}
          onDone={done}
          onCancel={() => setForm(undefined)}
        />
      ) : selected ? (
        <section className={styles.panel}>
          <div className={styles.top}>
            <button
              type="button"
              className="g-btn"
              disabled={busy}
              onClick={() => {
                setSelected(undefined);
                setNotice("");
              }}
            >
              ← 내 콘텐츠
            </button>
            <div className={styles.row}>
              <CreatorStatus value={selected.status} />
              <button
                type="button"
                className="g-btn"
                disabled={busy}
                onClick={() => open(selected)}
              >
                새로고침
              </button>
              {selected.status !== "suspended" && (
                <button
                  type="button"
                  className="g-btn g-btn--primary"
                  disabled={busy}
                  onClick={() => {
                    setForm("version");
                    setNotice("");
                  }}
                >
                  새 버전 제출
                </button>
              )}
            </div>
          </div>
          <div>
            <h2>{selected.title}</h2>
            <p className={styles.muted}>
              {itemKinds[selected.kind]} · {selected.author} ·{" "}
              {selected.publishedVersion
                ? `공개 버전 v${selected.publishedVersion}`
                : "공개 전"}
            </p>
          </div>
          <div className={styles.columns}>
            <div className={styles.list}>
              <h3 className={styles.sectionTitle}>버전 이력</h3>
              {selected.versions.map((v) => (
                <button
                  type="button"
                  className={styles.item}
                  key={v.version}
                  aria-pressed={version === v.version}
                  onClick={() => {
                    setVersion(v.version);
                    setAppeal(undefined);
                  }}
                >
                  <div>
                    <strong>
                      v{v.version}
                      {selected.publishedVersion === v.version &&
                        (selected.status === "suspended"
                          ? " · 배포 중단 버전"
                          : " · 공개 중")}
                    </strong>
                    <small>{dateLabel(v.submittedAt)}</small>
                  </div>
                  <CreatorStatus value={v.status} />
                </button>
              ))}
            </div>
            {chosen && (
              <div className={styles.panel}>
                <div className={styles.top}>
                  <h3 className={styles.sectionTitle}>
                    v{chosen.version} 상세
                  </h3>
                  <CreatorStatus value={chosen.status} />
                </div>
                <VersionFacts version={chosen} />
                <VersionPreview version={chosen} />
                {chosen.reviewedAt && (
                  <p className={styles.muted}>
                    심사 일시 {dateLabel(chosen.reviewedAt)}
                  </p>
                )}
                {chosen.reviewNote && (
                  <p className={styles.bodyText}>{chosen.reviewNote}</p>
                )}
                {chosen.status === "rejected" &&
                  chosen.version > (selected.publishedVersion || 0) &&
                  !openAppeal({ version: chosen.version }) && (
                    <button
                      type="button"
                      className="g-btn"
                      onClick={() => setAppeal({ version: chosen.version })}
                    >
                      반려에 이의 제기
                    </button>
                  )}
              </div>
            )}
          </div>
          {!!suspensions.length && (
            <div className={styles.history}>
              <h3 className={styles.sectionTitle}>배포 중단</h3>
              {suspensions.map((suspension) => (
                <div key={suspension.id}>
                  <p>{suspension.reason}</p>
                  <small className={styles.muted}>
                    {dateLabel(suspension.createdAt)}
                  </small>
                  {!openAppeal({ suspendId: suspension.id }) && (
                    <button
                      type="button"
                      className="g-btn"
                      onClick={() => setAppeal({ suspendId: suspension.id })}
                    >
                      이 중단에 이의 제기
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
          {appeal && (
            <div className={styles.panel}>
              <h3 className={styles.sectionTitle}>
                이의 제기{" "}
                {appeal.version ? `· v${appeal.version}` : "· 배포 중단"}
              </h3>
              <AppealForm
                key={appeal.version || appeal.suspendId}
                item={selected}
                target={appeal}
                onCancel={() => setAppeal(undefined)}
                onDone={(record) => {
                  setSelected((before) =>
                    before
                      ? { ...before, appeals: [...before.appeals, record] }
                      : before,
                  );
                  setAppeal(undefined);
                  setNotice("이의 제기를 접수했어요.");
                  void run(load);
                }}
              />
            </div>
          )}
          <div className={styles.history}>
            <h3 className={styles.sectionTitle}>이의 제기 이력</h3>
            {!selected.appeals.length && (
              <p className={styles.muted}>아직 이의 제기가 없어요.</p>
            )}
            {selected.appeals.map((record) => (
              <div key={record.id}>
                <div className={styles.top}>
                  <strong>
                    {record.target === "rejection"
                      ? `v${record.version} 반려`
                      : "배포 중단"}
                  </strong>
                  <CreatorStatus value={record.status} />
                </div>
                <p>{record.reason}</p>
                <small className={styles.muted}>
                  {dateLabel(record.createdAt)}
                </small>
                {record.decisionNote && (
                  <p className={styles.bodyText}>{record.decisionNote}</p>
                )}
              </div>
            ))}
          </div>
        </section>
      ) : (
        <section className={styles.panel}>
          <div className={styles.top}>
            <h2>내 콘텐츠</h2>
            <button
              type="button"
              className="g-btn"
              disabled={busy}
              onClick={() => void run(load)}
            >
              새로고침
            </button>
          </div>
          {busy && !items && <p role="status">제출 목록을 불러오는 중…</p>}
          {items?.length === 0 && (
            <p className={styles.muted}>
              아직 제출한 콘텐츠가 없어요. 새 콘텐츠를 제출해 보세요.
            </p>
          )}
          <div className={styles.list}>
            {items?.map((item) => (
              <button
                type="button"
                className={styles.item}
                disabled={busy}
                key={item.id}
                onClick={() => open(item)}
              >
                <div>
                  <strong>{item.title}</strong>
                  <small>
                    {itemKinds[item.kind]} · v{item.currentVersion}
                    {item.publishedVersion
                      ? ` · 공개 v${item.publishedVersion}`
                      : ""}{" "}
                    · {dateLabel(item.updatedAt)}
                  </small>
                </div>
                <CreatorStatus
                  value={
                    item.versions.some((v) => v.status === "pending") &&
                    item.status !== "suspended"
                      ? "pending"
                      : item.status
                  }
                />
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

export function ReportForm({
  itemId,
  founder,
}: {
  itemId: string;
  founder: Founder;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<ReportReason | "">("");
  const [detail, setDetail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sent, setSent] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !reason) return;
    setBusy(true);
    setError("");
    try {
      await submitOnce(founder.userId, `/items/${itemId}/report`, {
        reason,
        detail,
      });
      setSent(true);
      setOpen(false);
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }
  if (sent)
    return (
      <p role="status" className={styles.success}>
        신고를 접수했어요.
      </p>
    );
  return open ? (
    <form className={styles.panel} onSubmit={submit}>
      <h3 className={styles.sectionTitle}>콘텐츠 신고</h3>
      <div className={styles.form}>
        <label>
          신고 사유
          <select
            aria-label="신고 사유"
            required
            disabled={busy}
            value={reason}
            onChange={(e) => setReason(e.target.value as ReportReason)}
          >
            <option value="">신고 사유 선택</option>
            {Object.entries(reportReasons).map(([key, label]) => (
              <option value={key} key={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          상세 내용
          <textarea
            disabled={busy}
            value={detail}
            onChange={(e) => setDetail(e.target.value)}
            required
            minLength={5}
            maxLength={500}
          />
        </label>
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        <div className={styles.row}>
          <button type="submit" className="g-btn g-btn--live" disabled={busy}>
            {busy ? "접수 중…" : "신고 접수"}
          </button>
          <button
            type="button"
            className="g-btn"
            disabled={busy}
            onClick={() => setOpen(false)}
          >
            취소
          </button>
        </div>
      </div>
    </form>
  ) : (
    <button type="button" className="g-btn" onClick={() => setOpen(true)}>
      신고하기
    </button>
  );
}
