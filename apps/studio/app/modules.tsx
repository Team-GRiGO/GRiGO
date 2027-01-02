import type { ReactNode } from "react";
import type { ModuleState } from "./api";
import styles from "./modules.module.css";

const NAMES: Record<string, string> = {
  customers: "방문자 로그인",
  forms: "신청 받기",
  booking: "예약 받기",
};
export const moduleName = (id: string) =>
  Object.hasOwn(NAMES, id) ? NAMES[id] : "아직 지원하지 않는 기능";

// 템플릿에 필요한 기능과 지금 상태. 마켓에서는 받기 전에, 제작 화면에서는 공개하기 전에 보여준다.
export function ModuleList({
  modules,
  setup,
  action,
}: {
  modules: ModuleState[];
  // 설정이 필요한 기능 옆에 쓰는 말
  setup: (module: ModuleState) => string;
  action?: (module: ModuleState) => ReactNode;
}) {
  return (
    <ul className={styles.list}>
      {modules.map((m) => (
        <li key={m.id}>
          <b>{moduleName(m.id)}</b>
          <span data-state={m.state}>
            {m.state === "ready"
              ? "준비됐어요"
              : m.state === "unsupported"
                ? "지금은 쓸 수 없어요"
                : setup(m)}
          </span>
          {m.state === "setup" && action?.(m)}
        </li>
      ))}
    </ul>
  );
}
