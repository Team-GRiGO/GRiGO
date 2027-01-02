import type { ReactNode } from "react";
import styles from "./page.module.css";

// 운영자 뷰 시안의 선 아이콘. 24칸이며 색은 글자색을 따른다.
const shapes = {
  home: "M5 12H3l9-9 9 9h-2M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7M9 21v-6a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v6",
  list: "M9 6h11M9 12h11M9 18h11M5 6v.01M5 12v.01M5 18v.01",
  users: "M5 7a4 4 0 1 0 8 0 4 4 0 1 0-8 0M3 21v-2a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v2M16 3.13a4 4 0 0 1 0 7.75M21 21v-2a4 4 0 0 0-3-3.85",
  shield: "M12 3a12 12 0 0 0 8.5 3A12 12 0 0 1 12 21 12 12 0 0 1 3.5 6 12 12 0 0 0 12 3",
  coin: "M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M14.8 9A2 2 0 0 0 13 8h-2a2 2 0 1 0 0 4h2a2 2 0 1 1 0 4h-2a2 2 0 0 1-1.8-1M12 7v10",
  chart: "M4 19h16M4 15l4-6 4 2 4-5 4 4",
  logout: "M14 8V6a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h7a2 2 0 0 0 2-2v-2M9 12h12l-3-3M18 15l3-3",
  login: "M15 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h7a2 2 0 0 0 2-2v-2M21 12H8l3-3M11 15l-3-3",
  alert: "M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 8v4M12 16h.01",
  bolt: "M13 3v7h6l-8 11v-7H5l8-11",
  refresh: "M20 11A8.1 8.1 0 0 0 4.5 9M4 5v4h4M4 13a8.1 8.1 0 0 0 15.5 2M20 19v-4h-4",
  ok: "M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M9 12l2 2 4-4",
  clock: "M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 7v5l3 3",
};
export type IconName = keyof typeof shapes;

export function Icon({ name, small }: { name: IconName; small?: boolean }) {
  return (
    <svg className={small ? styles.iconSmall : styles.icon} viewBox="0 0 24 24" aria-hidden="true">
      <path d={shapes[name]} />
    </svg>
  );
}

// 정상 초록, 실패·대기 빨강, 진행 중 파랑, 꺼짐·기록 없음 회색. DESIGN.md의 운영자 뷰 색.
const pillIcons = { ok: "ok", bad: "alert", run: "clock", wait: "clock", off: "alert" } as const;
export type PillKind = keyof typeof pillIcons;

export function Pill({ kind, children }: { kind: PillKind; children: ReactNode }) {
  return (
    <span className={styles.pill + " " + styles[kind]}>
      <Icon name={pillIcons[kind]} small />
      {children}
    </span>
  );
}

// 아직 모으지 않는 값. 0으로 오해하지 않게 늘 이 표시를 쓴다.
export function NoData() {
  return <Pill kind="off">수집 전</Pill>;
}

export function LookupFailed() {
  return <Pill kind="bad">조회 실패</Pill>;
}

// columns: "4" 네 칸, "21" 넓은 칸과 좁은 칸, "11" 같은 두 칸. 없으면 한 칸.
export function Grid({ columns, children }: { columns?: "4" | "21" | "11"; children: ReactNode }) {
  return <div className={styles.grid + (columns ? " " + styles["g" + columns] : "")}>{children}</div>;
}

export function Card({
  title, note, label, children,
}: {
  title: ReactNode;
  note?: ReactNode;
  // 화면 낭독기가 구역 이름으로 읽을 말
  label?: string;
  children?: ReactNode;
}) {
  return (
    <section className={styles.card} aria-label={label}>
      <h3>{title}</h3>
      {note && <p className={styles.cardNote}>{note}</p>}
      {children}
    </section>
  );
}

// value가 null이면 아직 모으지 않는 값이다.
export function Kpi({
  icon, label, value, unit, sub, onClick,
}: {
  icon: IconName;
  label: string;
  value: ReactNode | null;
  unit?: string;
  sub: ReactNode;
  onClick?: () => void;
}) {
  const body = (
    <>
      <span className={styles.kpiLabel}><Icon name={icon} />{label}</span>
      <span className={styles.kpiValue}>
        <b>{value ?? "–"}</b>
        {value !== null && unit && <small>{unit}</small>}
      </span>
      <span className={styles.kpiSub}>{sub}</span>
    </>
  );
  const name = styles.card + " " + styles.kpi;
  return onClick
    ? <button type="button" className={name} onClick={onClick}>{body}</button>
    : <div className={name}>{body}</div>;
}

export function Pair({ name, children }: { name: ReactNode; children: ReactNode }) {
  return <div className={styles.pair}><span>{name}</span><strong>{children}</strong></div>;
}

// 좁은 화면에서는 표만 가로로 민다. 줄은 <tr>로 넘긴다.
export function Table({ label, columns, children }: { label: string; columns: string[]; children: ReactNode }) {
  return (
    <div className={styles.scroll} role="region" aria-label={label} tabIndex={0}>
      <table>
        <thead><tr>{columns.map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function Note({ children }: { children: ReactNode }) {
  return <p className={styles.note}>{children}</p>;
}

export function Shielded({ children }: { children: ReactNode }) {
  return <p className={styles.shielded}><Icon name="shield" small /><span>{children}</span></p>;
}

export function More({ summary, children }: { summary: string; children: ReactNode }) {
  return <details className={styles.more}><summary>{summary}</summary>{children}</details>;
}

// 화면 제목과 새로고침. 다시 불러오는 방법이 화면마다 달라 각 화면이 직접 그린다.
export function Top({
  title, note, state, onRefresh, disabled, children,
}: {
  title: string;
  note: ReactNode;
  // 제목 오른쪽의 상태 표시
  state?: ReactNode;
  onRefresh: () => void;
  disabled?: boolean;
  children?: ReactNode;
}) {
  return (
    <header className={styles.top}>
      <div><h1>{title}</h1><p>{note}</p></div>
      <div className={styles.actions}>
        {state}
        {children}
        <button type="button" className={styles.btn} disabled={disabled} onClick={onRefresh}>
          <Icon name="refresh" small />새로고침
        </button>
      </div>
    </header>
  );
}
