// 사이트 주인이 공개를 내린 동안 방문자에게 보이는 화면. 누가 왜 내렸는지는 알리지 않는다.
// children은 예약자가 본인 예약을 확인하는 버튼이다.
export function Closed({ children }: { children?: React.ReactNode }) {
  return (
    <main className="closed">
      <svg
        width="40"
        height="40"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
      </svg>
      <h1>잠시 점검 중이에요</h1>
      <p>
        지금은 사이트를 볼 수 없어요.
        <br />
        나중에 다시 방문해 주세요.
      </p>
      {children}
    </main>
  );
}
