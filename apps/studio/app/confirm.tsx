import { ReactNode, RefObject, useId } from "react";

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
