import { Icon } from "./icons";
import { HomeLink, Star } from "./logo";

// 404와 500 화면. 제작 화면이 고장 나도 보이도록 studio.tsx의 부품은 쓰지 않는다.
// 주소나 화면이 잘못된 상태라 첫 화면도 새로 연다.
const Top = () => (
  <header className="g-nav g-nav--studio g-nav--fixed">
    <HomeLink href="/" />
  </header>
);

export function Missing() {
  return (
    <>
      <Top />
      <main className="g-empty g-session">
        <div>
          <div className="g-status-code">
            404
            <Star className="g-status-star" />
          </div>
          <h2>찾는 페이지가 없어요</h2>
          <p>주소가 바뀌었거나 지워진 페이지예요.</p>
          <a className="g-btn g-btn--primary g-btn--lg" href="/">
            첫 화면으로 가기
          </a>
        </div>
      </main>
    </>
  );
}

export function Broken() {
  return (
    <>
      <Top />
      <main className="g-empty g-session">
        <div role="alert">
          <Star className="g-status-star" />
          <h2>화면을 열지 못했어요</h2>
          <p>잠시 후 다시 시도해 주세요.</p>
          <button
            className="g-btn g-btn--primary g-btn--lg g-retry"
            type="button"
            onClick={() => location.reload()}
          >
            <Icon d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8M21 3v5h-5" />
            다시 시도
          </button>
        </div>
      </main>
    </>
  );
}
