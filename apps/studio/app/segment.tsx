// 둘 중 하나를 골라 보는 버튼(.g-seg)
export function Segment<T extends string>({
  label,
  options,
  value,
  onPick,
}: {
  label: string;
  options: readonly (readonly [key: T, name: string])[];
  value: T;
  onPick: (key: T) => void;
}) {
  return (
    <div className="g-seg" role="group" aria-label={label}>
      {options.map(([key, name]) => (
        <button
          key={key}
          type="button"
          aria-pressed={key === value}
          onClick={() => onPick(key)}
        >
          {name}
        </button>
      ))}
    </div>
  );
}
