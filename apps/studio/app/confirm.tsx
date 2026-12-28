import { ReactNode, RefObject, useEffect, useId, useRef } from "react";

// 되돌리기 어려운 일을 하기 전에 한 번 더 묻는 팝업. 왼쪽은 그만두기, 오른쪽은 실행이다.
export function Confirm({
  pop,
  title,
  children,
  cancel = "취소",
  onCancel,
  action,
  onAction,
  disabled,
  busy = false,
  onClose,
}: {
  pop: RefObject<HTMLDialogElement | null>;
  title: string;
  children: ReactNode;
  cancel?: string;
  // 팝업을 닫은 뒤에 부른다.
  onCancel?: () => void;
  action: string;
  onAction?: () => void;
  disabled?: boolean;
  // 실행하는 중에는 닫지 않는다.
  busy?: boolean;
  onClose?: () => void;
}) {
  const id = useId();
  return (
    <dialog
      ref={pop}
      className="g-dialog"
      role="alertdialog"
      aria-labelledby={id}
      onCancel={(e) => busy && e.preventDefault()}
      onClose={onClose}
    >
      <h2 id={id}>{title}</h2>
      {children}
      <div className="g-dialog-btns">
        <button
          type="button"
          className="g-dialog-cancel"
          disabled={busy}
          onClick={() => {
            pop.current?.close();
            onCancel?.();
          }}
        >
          {cancel}
        </button>
        <button
          type="button"
          className="g-dialog-danger"
          disabled={disabled || busy}
          onClick={onAction}
        >
          {action}
        </button>
      </div>
    </dialog>
  );
}

// 둘 중 하나를 꼭 골라야 하는 팝업. 어느 쪽도 위험한 선택이 아니라 빨간 버튼을 쓰지 않는다.
// 고르면 부르는 쪽에서 없앤다. 그 전에는 닫히지 않는다.
export function Choose({
  title,
  children,
  options,
}: {
  title: string;
  children: ReactNode;
  options: [label: string, onPick: () => void][];
}) {
  const id = useId(),
    pop = useRef<HTMLDialogElement>(null);
  function open() {
    if (!pop.current || pop.current.open) return;
    pop.current.showModal();
    // Enter를 눌러 첫 버튼이 바로 골라지지 않게 팝업에 포커스를 둔다.
    pop.current.focus();
  }
  useEffect(open, []);
  return (
    <dialog
      ref={pop}
      className="g-dialog"
      role="alertdialog"
      aria-labelledby={id}
      tabIndex={-1}
      onCancel={(e) => e.preventDefault()}
      // Esc를 거듭 누르면 브라우저가 막지 않고 닫는다. 그때는 다시 연다.
      onClose={open}
    >
      <h2 id={id}>{title}</h2>
      {children}
      <div className="g-dialog-btns g-dialog-btns--choice">
        {options.map(([label, onPick]) => (
          <button
            key={label}
            type="button"
            className="g-dialog-cancel"
            onClick={onPick}
          >
            {label}
          </button>
        ))}
      </div>
    </dialog>
  );
}
