import { HomeLink } from "./logo";
import { PolicyLinks } from "./policy-links";
import type { PolicyText } from "./policy-text";
import styles from "./policy.module.css";

// 공개 문서의 본문과 목차는 정적 HTML에 포함한다. 로그인이나 API 조회가 필요 없다.
export function Policy({ current, text }: { current: "privacy" | "terms"; text: PolicyText }) {
  return (
    <div className={styles.document}>
      <header className={styles.header}>
        <HomeLink href="/" />
        <PolicyLinks current={current} />
      </header>
      <main>
        <div className={styles.heading}>
          <div className={styles.meta}>
            <strong>검토용 초안</strong>
            <time dateTime="2027-01-02">작성일 2027년 1월 2일</time>
          </div>
          <h1 id="policy-title" tabIndex={-1}>{text.title}</h1>
          <p>정식 고지 전의 문서로, 검토 과정에서 내용이 바뀔 수 있습니다.</p>
          <p>{text.intro}</p>
        </div>
        <nav className={styles.contents} aria-label="목차">
          <h2>목차</h2>
          <ol>
            {text.sections.map(({ title }, i) => (
              <li key={title}><a href={"#section-" + (i + 1)}>{title}</a></li>
            ))}
          </ol>
        </nav>
        <div className={styles.sections}>
          {text.sections.map(({ title, body }, i) => (
            <section key={title} id={"section-" + (i + 1)} tabIndex={-1}>
              <h2>{i + 1}. {title}</h2>
              {body.map((paragraph, index) => <p key={index}>{paragraph}</p>)}
            </section>
          ))}
          <footer>
            <a href="#policy-title">맨 위로 ↑</a>
            <a href="/">GRiGO 홈으로</a>
          </footer>
        </div>
      </main>
    </div>
  );
}
