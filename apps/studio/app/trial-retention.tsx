"use client";
import React, { useState } from "react";
import { offline } from "@grigo/renderer";
import { control } from "./api";
import styles from "./trial-retention.module.css";

// Display examples from infra/smoke/trial_privacy.py only. No account or record inputs.
const roles = {
  owner: "사이트 1 창업자", self: "사이트 1 본인", operator: "사이트 1 상담 관리자",
  viewer: "조회 전용 담당자", other: "다른 계정", second: "사이트 2 창업자",
};
const scenarios = {
  pending: "정책 미정", before: "복원 전", restored: "복원 후", stale: "오래된 기준으로 복원",
  until: "방문 기록 만료 직전", expired: "방문 기록 만료 정각", closed: "본인 탈퇴 후", empty: "자료 없음",
};
type Role = keyof typeof roles;
type Scenario = keyof typeof scenarios;

function visible(role: Role, scenario: Scenario) {
  if (role === "other" || role === "viewer" || ["pending", "stale", "empty"].includes(scenario)) return [];
  if (scenario === "until" || scenario === "expired")
    return role === "self" && scenario === "until" ? ["방문 기록"] : [];
  if (role === "second") return ["신청", "예약"];
  if (scenario === "closed") return [];
  if (role === "operator") return ["상담"];
  if (role === "owner") return scenario === "before" ? ["신청", "예약"] : ["예약"];
  return scenario === "before"
    ? ["계정", "회원", "예약", "첨부", "생성본", "상담", "방문 기록"]
    : ["계정", "회원", "예약", "상담"];
}

const local = (name: string) => ["localhost", "127.0.0.1", "[::1]"].includes(name);
export function TrialRetention() {
  if (process.env.NEXT_PUBLIC_TRIAL_RETENTION !== "1" || offline ||
      process.env.NEXT_PUBLIC_AUTH_MODE !== "mock" || process.env.NEXT_PUBLIC_FOUNDER_AUTH_MODE !== "mock" ||
      typeof window === "undefined" || !local(window.location.hostname)) return null;
  const api = control();
  if (!URL.canParse(api, window.location.origin) || !local(new URL(api, window.location.origin).hostname)) return null;
  return <RetentionPreview />;
}

function RetentionPreview() {
  const [role, setRole] = useState<Role>("owner");
  const [scenario, setScenario] = useState<Scenario>("pending");
  const items = visible(role, scenario);
  const held = scenario === "pending" || scenario === "stale";
  const expiry = scenario === "until" || scenario === "expired";
  const next: Scenario = scenario === "until" ? "expired" : scenario === "expired" ? "until"
    : scenario === "before" || scenario === "stale" ? "restored" : "before";
  return (
    <section className={styles.section} aria-labelledby="retention-title">
      <header><h2 id="retention-title">보관 기준 연습</h2><span>검토용 시안</span></header>
      <p>정책 책임자와 보관 기간은 아직 미정이에요. 가상 자료로만 연습해요. 실제 자료를 읽거나 저장·삭제하지 않아요.</p>
      <div className={styles.options}>
        <label>시험 역할
          <select value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {Object.entries(roles).map(([id, text]) => <option key={id} value={id}>{text}</option>)}
          </select>
        </label>
        <label>시험 상황
          <select value={scenario} onChange={(e) => setScenario(e.target.value as Scenario)}>
            {Object.entries(scenarios).map(([id, text]) => <option key={id} value={id}>{text}</option>)}
          </select>
        </label>
      </div>
      <div className={styles.result} role="status" aria-atomic="true">
        <strong>{held ? "조회 보류" : "볼 수 있는 항목"} · {items.length}건</strong>
        {items.length > 0 && <p>{items.join(" · ")}</p>}
        {scenario === "pending" && <p>기준을 정하지 않아 모두 가려요. 복원 전후의 예시를 비교해 보세요.</p>}
        {scenario === "empty" && <p>비교할 자료가 없어요. 복원 전 예시부터 살펴보세요.</p>}
        {!held && scenario !== "empty" && !items.length && <p>이 역할에서 볼 수 있는 자료가 없어요.</p>}
        {expiry && <p>사이트 1의 방문 기록만 비교해요. 본인도 만료 시각부터 볼 수 없어요.</p>}
        {scenario === "restored" && role === "owner" && (
          <p>동의를 철회한 신청은 다시 보이지 않아요. 두 가상 사이트의 사본 46개 중 동의 철회 3개, 첨부 삭제 3개, 관련 생성본 4개, 방문 만료 3개, 로그인 세션 4개를 걸렀어요.</p>
        )}
        {scenario === "restored" && role === "self" && <p>비회원 신청은 본인 계정과 연결하지 않아요.</p>}
      </div>
      {scenario === "stale" && <p className={styles.error} role="alert">
        백업 속 기준이 오래돼 확인하지 못했어요. 최신 시험 기준으로 다시 확인해 주세요.
      </p>}
      <button type="button" className="g-btn g-btn--primary" onClick={() => setScenario(next)}>
        {scenario === "stale" ? "최신 기준으로 다시 확인" : next === "restored" ? "가상 복원하기" : scenarios[next] + " 보기"}
      </button>
    </section>
  );
}
