"use client";

import React, { useEffect, useState } from "react";
import { control } from "./api";
import styles from "./trial-briefing.module.css";

type Profile = {
  industry: string;
  region: string;
  staff: number | null;
  interests: string[];
  exclusions: string[];
  frequency: "manual" | "daily" | "weekly";
};
const changes = { amend: "마감일 연장", expire: "마감", withdraw: "철회" };
const trialFields = { price: "가격", refund: "환불", terms: "약관" };
type TrialField = keyof typeof trialFields;
type Wording = { before: string; after: string };
type Notice = {
  id: string;
  issuer: string;
  title: string;
  summary: string;
  url: string;
  published: string;
  effective: string;
  deadline: string;
  collected: string;
  status: "active" | "expired" | "withdrawn";
  history: {
    at: string;
    action: keyof typeof changes;
    before: string;
    after: string;
  }[];
};
type Card = {
  id: string;
  topic: string;
  choice: "show" | "dismiss" | "later";
  question: string | null;
  impact: string;
  next: string;
  preview: string | null;
  review?: Partial<Record<TrialField, Wording>>;
  trialCopy?: Partial<Record<TrialField, string>>;
};
type Snapshot = {
  version: number;
  profile: Profile | null;
  options: Record<"industry" | "region" | "topic", string[]>;
  savedAt?: string;
  stale?: boolean;
  metrics?: {
    state: "recorded" | "off" | "unpublished";
    asOf?: string;
    visitors?: number;
  } | null;
  context?: string | null;
  cards: Card[];
  sources: Notice[];
};
type Action =
  keyof typeof changes | "preview" | "dismiss" | "later" | "restore";

function Conditions({
  data,
  save,
}: {
  data: Snapshot;
  save: (profile: Profile) => void;
}) {
  const { options, profile } = data;
  return (
    <form
      className={styles.form}
      onSubmit={(e) => {
        e.preventDefault();
        const fields = new FormData(e.currentTarget);
        const staff = fields.get("staff");
        save({
          industry: String(fields.get("industry")),
          region: String(fields.get("region")),
          staff: staff ? Number(staff) : null,
          interests: options.topic.filter((t) => fields.get(t) === "include"),
          exclusions: options.topic.filter((t) => fields.get(t) === "exclude"),
          frequency: fields.get("frequency") as Profile["frequency"],
        });
      }}
    >
      <label>
        업종
        <select name="industry" defaultValue={profile?.industry}>
          {options.industry.map((value) => (
            <option key={value}>{value}</option>
          ))}
        </select>
      </label>
      <label>
        지역
        <select name="region" defaultValue={profile?.region}>
          {options.region.map((value) => (
            <option key={value}>{value}</option>
          ))}
        </select>
      </label>
      <label>
        직원 수
        <input
          name="staff"
          type="number"
          min={0}
          max={100000}
          defaultValue={profile?.staff ?? ""}
          placeholder="미확인"
        />
      </label>
      <label>
        알림 희망 주기
        <select name="frequency" defaultValue={profile?.frequency ?? "manual"}>
          <option value="manual">직접 확인</option>
          <option value="daily">매일</option>
          <option value="weekly">매주</option>
        </select>
      </label>
      <p>관심을 고르면 해당 주제만 봐요. 시험 중에는 알림을 보내지 않아요.</p>
      {options.topic.map((topic) => (
        <label key={topic}>
          {topic}
          <select
            name={topic}
            defaultValue={
              profile?.interests.includes(topic)
                ? "include"
                : profile?.exclusions.includes(topic)
                  ? "exclude"
                  : "all"
            }
          >
            <option value="all">기본</option>
            <option value="include">관심</option>
            <option value="exclude">제외</option>
          </select>
        </label>
      ))}
      <button type="submit" className={styles.primary}>
        사업 조건 저장
      </button>
    </form>
  );
}

function Evidence({ source }: { source: Notice }) {
  return (
    <details className={styles.evidence}>
      <summary>자세히 보기</summary>
      <p>{source.summary}</p>
      <p>
        {source.issuer} · 가상 출처
        <br />
        {source.url}
      </p>
      <p>
        게시 {source.published} · 수집 {source.collected}
        <br />
        시행 {source.effective} · 마감 {source.deadline}
      </p>
      {source.history.map((h) => (
        <p key={h.action}>
          {h.at.slice(0, 10)} {changes[h.action]}{" "}
          {h.before !== h.after && h.before + " → " + h.after}
        </p>
      ))}
    </details>
  );
}

function ReviewWording({
  field,
  pair,
  current,
  decide,
}: {
  field: TrialField;
  pair: Wording;
  current: string;
  decide: (action: "approve" | "undo") => void;
}) {
  const [checked, check] = useState(false);
  const title = trialFields[field];
  const applied = current === pair.after;
  return (
    <details className={styles.wording}>
      <summary>
        {title} 문구 · {applied ? "사본에 반영됨" : "검토하기"}
      </summary>
      <dl>
        <dt>변경 전</dt>
        <dd>{pair.before}</dd>
        <dt>변경 후</dt>
        <dd>{pair.after}</dd>
      </dl>
      <p>현재 시험 사본 · {current}</p>
      {!applied && (
        <label>
          <input
            type="checkbox"
            checked={checked}
            onChange={(e) => check(e.currentTarget.checked)}
          />
          {title} 문구의 변경 전후를 확인했어요
        </label>
      )}
      <button
        type="button"
        disabled={!applied && !checked}
        onClick={() => decide(applied ? "undo" : "approve")}
      >
        {applied ? title + " 문구 되돌리기" : "시험 사본의 " + title + " 변경 승인"}
      </button>
    </details>
  );
}

export function TrialBriefing({ site }: { site: string }) {
  const [data, show] = useState<Snapshot>();
  const [editing, edit] = useState(false);
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [attempt, retry] = useState(0);
  const url =
    control() + "/v1/sites/" + encodeURIComponent(site) + "/trial/briefing";

  useEffect(() => {
    const controller = new AbortController();
    fail("");
    fetch(url, {
      credentials: "include",
      cache: "no-store",
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]),
    })
      .then(async (r) => {
        if (!r.ok) throw Error();
        const current: Snapshot = await r.json();
        if (!controller.signal.aborted) {
          show(current);
          edit(!current.profile);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted)
          fail("저장한 브리핑을 불러오지 못했어요.");
      });
    return () => controller.abort();
  }, [url, attempt]);

  async function update(path: string, body: object) {
    if (!data || busy) return;
    wait(true);
    try {
      const r = await fetch(url + path, {
        method: "POST",
        credentials: "include",
        signal: AbortSignal.timeout(10_000),
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ version: data.version, ...body }),
      });
      if (r.status === 409)
        return fail(
          "조건이나 공고가 바뀌었어요. 최신 내용을 다시 확인해 주세요.",
        );
      if (!r.ok) throw Error();
      show(await r.json());
      edit(false);
    } catch {
      fail("저장 결과를 확인하지 못했어요. 다시 불러와 주세요.");
    } finally {
      wait(false);
    }
  }
  const act = (noticeId: string, action: Action) =>
    update("/actions", { noticeId, action });
  const active = data?.cards.filter((c) => c.choice === "show") ?? [];
  const primary = active.find((c) => c.question || !c.preview)?.id;
  const hidden = data?.cards.filter((c) => c.choice !== "show") ?? [];
  const source = (id: string) => data!.sources.find((n) => n.id === id)!;

  return (
    <section aria-label="업종별 정책 브리핑" className={styles.panel}>
      <h2>
        업종별 정책 브리핑 <span>시험</span>
      </h2>
      <p>모든 공고와 기관은 가상입니다. 실제 지원 자격을 판단하지 않아요.</p>
      {error ? (
        <div role="alert">
          {error}{" "}
          <button
            type="button"
            onClick={() => {
              show(undefined);
              retry((n) => n + 1);
            }}
          >
            다시 불러오기
          </button>
        </div>
      ) : !data ? (
        <p role="status">저장한 내용을 불러오는 중이에요.</p>
      ) : (
        <fieldset disabled={busy} aria-busy={busy}>
          {editing ? (
            <>
              <Conditions
                data={data}
                save={(profile) => update("/profile", { profile })}
              />
              {data.profile && (
                <button type="button" onClick={() => edit(false)}>
                  취소
                </button>
              )}
            </>
          ) : (
            data.profile && (
              <>
                <p>
                  <strong>
                    {data.profile.industry} · {data.profile.region} ·{" "}
                    {data.profile.staff == null
                      ? "규모 미확인"
                      : data.profile.staff + "명"}
                  </strong>
                  <br />
                  {data.savedAt?.slice(0, 16).replace("T", " ")} 저장 · 한국
                  시간
                </p>
                <div className={styles.actions}>
                  <button type="button" onClick={() => edit(true)}>
                    조건 변경
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      update("/profile", { profile: data.profile })
                    }
                  >
                    방문 지표 갱신
                  </button>
                </div>
                {data.metrics?.state === "recorded" && (
                  <p>
                    {data.metrics.asOf} 기준 7일간 일별 방문자 합계{" "}
                    {data.metrics.visitors}명
                  </p>
                )}
                <p>
                  {data.stale
                    ? "공개 상태나 공고, 집계 기준이 바뀌었어요. 방문 지표를 갱신해 주세요."
                    : data.context}
                </p>
                {!data.stale && !active.length && (
                  <p>지금 조건에 맞는 새 공고가 없어요.</p>
                )}
                {active.map((card) => {
                  const notice = source(card.id);
                  return (
                    <article key={card.id} aria-label={notice.title}>
                      <small>
                        {card.topic} · {notice.deadline} 마감
                      </small>
                      <h3>{notice.title}</h3>
                      {card.question ? (
                        <p>자격 확인 보류 · {card.question}</p>
                      ) : (
                        <p>
                          {card.impact} {card.next}
                        </p>
                      )}
                      <Evidence source={notice} />
                      {card.preview && (
                        <div className={styles.preview}>
                          <strong>검토용 시안</strong>
                          <p>{card.preview}</p>
                          <small>
                            초안과 공개 페이지, 실제 거래 조건은 바뀌지 않아요.
                          </small>
                          {card.review && card.trialCopy && (
                            <>
                              <p>
                                아래 문구는 가상 예시예요. 승인한 문구만 이
                                시안의 시험 사본에 반영돼요. 시안이 사라지면
                                사본도 사라져요.
                              </p>
                              {(Object.keys(trialFields) as TrialField[]).map((field) => {
                                const pair = card.review?.[field];
                                const current = card.trialCopy?.[field];
                                if (!pair || !current) return null;
                                return (
                                  <ReviewWording
                                    key={data.version + field}
                                    field={field}
                                    pair={pair}
                                    current={current}
                                    decide={(action) =>
                                      update("/copy", {
                                        noticeId: card.id,
                                        field,
                                        action,
                                        before: pair.before,
                                        after: pair.after,
                                        confirmed: true,
                                      })
                                    }
                                  />
                                );
                              })}
                            </>
                          )}
                        </div>
                      )}
                      <div className={styles.actions}>
                        {card.question ? (
                          <button
                            type="button"
                            className={card.id === primary ? styles.primary : undefined}
                            onClick={() => edit(true)}
                          >
                            조건 보완
                          </button>
                        ) : (
                          !card.preview && (
                            <button
                              type="button"
                              className={card.id === primary ? styles.primary : undefined}
                              onClick={() => act(card.id, "preview")}
                            >
                              시안 만들기
                            </button>
                          )
                        )}
                        <button
                          type="button"
                          onClick={() => act(card.id, "later")}
                        >
                          나중에 보기
                        </button>
                        <button
                          type="button"
                          onClick={() => act(card.id, "dismiss")}
                        >
                          관심 없음
                        </button>
                      </div>
                    </article>
                  );
                })}
                {!!hidden.length && (
                  <details>
                    <summary>미뤄 두거나 숨긴 공고 {hidden.length}건</summary>
                    {hidden.map((c) => (
                      <p key={c.id}>
                        {c.choice === "later" ? "나중에" : "관심 없음"} ·{" "}
                        {source(c.id).title}{" "}
                        <button
                          type="button"
                          onClick={() => act(c.id, "restore")}
                        >
                          다시 보기
                        </button>
                      </p>
                    ))}
                  </details>
                )}
                <details>
                  <summary>시험 공고 변경과 이력</summary>
                  <p>
                    이 사이트의 시험 공고만 바뀌어요. 조건이나 근거가 바뀌면
                    이전 시안은 사라져요. 알림 주기만 바꾸면 시안은 그대로예요.
                  </p>
                  {data.sources.map((notice) => (
                    <article key={notice.id}>
                      <strong>{notice.title}</strong>
                      <Evidence source={notice} />
                      {notice.status !== "active" ? (
                        <p>
                          {notice.status === "expired"
                            ? "마감된 공고"
                            : "철회된 공고"}
                        </p>
                      ) : (
                        <div className={styles.actions}>
                          {!notice.history.length && (
                            <button
                              type="button"
                              onClick={() => act(notice.id, "amend")}
                            >
                              마감일 연장
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => act(notice.id, "expire")}
                          >
                            마감 처리
                          </button>
                          <button
                            type="button"
                            onClick={() => act(notice.id, "withdraw")}
                          >
                            철회 처리
                          </button>
                        </div>
                      )}
                    </article>
                  ))}
                </details>
              </>
            )
          )}
        </fieldset>
      )}
    </section>
  );
}
