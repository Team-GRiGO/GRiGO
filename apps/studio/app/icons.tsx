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
