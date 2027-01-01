import styles from "./policy.module.css";

export function PolicyLinks({ current }: { current?: "privacy" | "terms" }) {
  return (
    <nav aria-label="이용 안내" className={styles.links}>
      <a href="/privacy" aria-current={current === "privacy" ? "page" : undefined}>
        개인정보 처리방침
      </a>
      <a href="/terms" aria-current={current === "terms" ? "page" : undefined}>
        서비스 이용약관
      </a>
    </nav>
  );
}
