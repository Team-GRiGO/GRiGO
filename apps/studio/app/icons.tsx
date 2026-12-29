// 여러 화면이 함께 쓰는 모양
export const CLOSE = "M18 6 6 18M6 6l12 12";
export const DOWN = "m6 9 6 6 6-6";
export const RETRY =
  "M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8M21 3v5h-5";

// 선으로 그리는 24칸 아이콘. 색은 글자색을 따른다.
export function Icon({
  d,
  size = 14,
  weight = 2.4,
}: {
  d: string;
  size?: number;
  weight?: number;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={weight}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={d} />
    </svg>
  );
}
