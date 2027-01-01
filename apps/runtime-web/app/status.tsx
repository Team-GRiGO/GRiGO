// 방문자에게 보이는 404와 500 화면. 점검 중 화면(closed.tsx)과 같은 모양이다.
// 별은 apps/studio/app/logo.tsx에 있는 로고의 별과 같다.
const Star = () => (
  <svg className="closed-star" viewBox="294 90 24 24" aria-hidden="true">
    <path d="M295.783 103.4C294.483 102.919 294.483 101.081 295.783 100.6C299.868 99.0887 303.089 95.8678 304.6 91.7826C305.081 90.4833 306.919 90.4833 307.4 91.7826C308.911 95.8678 312.132 99.0887 316.217 100.6C317.517 101.081 317.517 102.919 316.217 103.4C312.132 104.911 308.911 108.132 307.4 112.217C306.919 113.517 305.081 113.517 304.6 112.217C303.089 108.132 299.868 104.911 295.783 103.4Z" />
  </svg>
);

// 공개한 적 없는 사이트와 없는 주소. 방문자가 돌아갈 곳을 알 수 없어 버튼을 두지 않는다.
export function Missing() {
  return (
    <main className="closed">
      <div role="alert">
        <div className="closed-code">
          404
          <Star />
        </div>
        <h1>사이트를 찾을 수 없어요</h1>
        <p>주소가 맞는지 확인해 주세요.</p>
      </div>
    </main>
  );
}

// 서버 오류, 연결 끊김, 화면 오류
export function Broken() {
  return (
    <main className="closed">
      <div role="alert">
        <Star />
        <h1>사이트를 불러오지 못했어요</h1>
        <p>잠시 후 다시 시도해 주세요.</p>
        <button type="button" onClick={() => location.reload()}>
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8M21 3v5h-5" />
          </svg>
          다시 시도
        </button>
      </div>
    </main>
  );
}

// 사이트를 불러오는 동안 보이는 화면. 글은 0.5초 뒤에 나타난다(closed.css).
export function Loading() {
  return (
    <main className="closed">
      <p role="status">
        <span className="closed-wait">사이트를 불러오고 있어요</span>
      </p>
    </main>
  );
}
