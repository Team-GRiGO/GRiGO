"use client";
import {
  DragEvent,
  KeyboardEvent,
  ReactNode,
  RefObject,
  useEffect,
  useRef,
  useState,
} from "react";

const hasFiles = (data: DataTransfer | null) =>
  !!data && Array.from(data.types).includes("Files");
const fileKey = (f: File) => [f.name, f.size, f.lastModified].join("/");

function Chip({
  name,
  picked,
  onRemove,
}: {
  name: string;
  // 미리보기에서 고른 요소
  picked?: boolean;
  onRemove: () => void;
}) {
  return (
    <li className={"g-chip g-file" + (picked ? " g-file--pick" : "")}>
      <span title={name}>{name}</span>
      <button
        type="button"
        aria-label={name + (picked ? " 선택 해제" : " 삭제")}
        onClick={onRemove}
      >
        <svg
          width="12"
          height="12"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <path d="M18 6 6 18M6 6l12 12" />
        </svg>
      </button>
    </li>
  );
}

// 첫 화면과 제작 화면이 함께 쓰는 입력창
export function PromptBox({
  label,
  placeholder,
  value,
  onChange,
  onSend,
  busy,
  onBlocked,
  typer,
  onFocusChange,
  input,
  about,
  onAboutClear,
  children,
}: {
  label: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
  // 보내지 않았으면 false를 돌려준다. 그때는 첨부를 남긴다.
  onSend: () => boolean;
  busy: boolean;
  // 있으면 입력을 막고 대신 부른다. 로그인 전 첫 화면에서 쓴다.
  onBlocked?: () => void;
  typer?: ReactNode;
  onFocusChange?: (focused: boolean) => void;
  input?: RefObject<HTMLTextAreaElement | null>;
  // 미리보기에서 고른 요소의 종류(제목, 버튼, 글)
  about?: string;
  onAboutClear?: () => void;
  children?: ReactNode;
}) {
  const [files, setFiles] = useState<File[]>([]),
    [dragging, setDragging] = useState(false);
  const picker = useRef<HTMLInputElement>(null),
    list = useRef<HTMLUListElement>(null),
    count = useRef(0);
  // 입력창을 빗나간 파일을 브라우저가 열어 화면을 떠나지 않게 한다.
  useEffect(() => {
    const keep = (e: globalThis.DragEvent) => {
      if (hasFiles(e.dataTransfer)) e.preventDefault();
    };
    addEventListener("dragover", keep);
    addEventListener("drop", keep);
    return () => {
      removeEventListener("dragover", keep);
      removeEventListener("drop", keep);
    };
  }, []);
  // 첨부는 아직 이 입력창에만 있다. 파일을 보내는 계약이 정해지면 onSend로 넘긴다.
  function attach(picked: File[]) {
    setFiles((now) => {
      const seen = new Set(now.map(fileKey));
      return [...now, ...picked.filter((f) => !seen.has(fileKey(f)))];
    });
  }
  // 파일을 더하면 방금 넣은 칩이 보이게 끝으로 넘긴다. 지울 때는 그대로 둔다.
  useEffect(() => {
    if (files.length > count.current)
      list.current?.scrollTo({ left: list.current.scrollWidth });
    count.current = files.length;
  }, [files]);
  function onDrop(e: DragEvent) {
    if (!hasFiles(e.dataTransfer)) return;
    e.preventDefault();
    setDragging(false);
    if (onBlocked) onBlocked();
    else attach(Array.from(e.dataTransfer.files));
  }
  function send() {
    if (!busy && onSend()) setFiles([]);
  }
  function onKeyDown(e: KeyboardEvent) {
    if (onBlocked) {
      // Tab 이동과 단축키는 그대로 두고, 글을 쓰려고 할 때만 막는다.
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key.length === 1 || e.key === "Enter" || e.keyCode === 229) {
        e.preventDefault();
        onBlocked();
      }
      return;
    }
    // 한글 조합 중 Enter는 글자 확정이다. 보내면 마지막 글자가 두 번 들어간다.
    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  }
  return (
    <div
      className={"g-prompt" + (typer ? " auto" : "")}
      onClickCapture={(e) => {
        // 막혀 있을 때는 입력창 안의 칩과 버튼까지 모두 막는다.
        if (!onBlocked) return;
        e.preventDefault();
        e.stopPropagation();
        onBlocked();
      }}
      onDragEnter={(e) => {
        if (!onBlocked && hasFiles(e.dataTransfer)) setDragging(true);
      }}
      onDrop={onDrop}
    >
      {about && (
        <ul className="g-files" aria-label="요청할 부분">
          <Chip name={about} picked onRemove={() => onAboutClear?.()} />
        </ul>
      )}
      {files.length > 0 && (
        <ul ref={list} className="g-files" aria-label="첨부한 파일">
          {files.map((f) => (
            <Chip
              key={fileKey(f)}
              name={f.name}
              onRemove={() => setFiles((now) => now.filter((x) => x !== f))}
            />
          ))}
        </ul>
      )}
      <div className="g-write">
        {typer}
        <textarea
          ref={input}
          aria-label={label}
          placeholder={placeholder}
          maxLength={2000}
          readOnly={!!onBlocked}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onFocus={() => onFocusChange?.(true)}
          onBlur={() => onFocusChange?.(false)}
          onKeyDown={onKeyDown}
        />
      </div>
      <input
        ref={picker}
        type="file"
        multiple
        hidden
        onChange={(e) => {
          // 값을 비우면 목록도 비워지므로 먼저 복사한다. 비워야 같은 파일을 다시 고를 수 있다.
          const picked = Array.from(e.target.files ?? []);
          e.target.value = "";
          attach(picked);
        }}
      />
      <div className="g-input-bar">
        <div className="g-chips">
          <button
            className="g-plus"
            type="button"
            aria-label="파일 첨부"
            onClick={() => picker.current?.click()}
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.4"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
          {children}
        </div>
        <button
          className="g-send"
          type="button"
          aria-label="보내기"
          disabled={busy}
          onClick={send}
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.6"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M12 19V5M5 12l7-7 7 7" />
          </svg>
        </button>
      </div>
      {dragging && (
        <div className="g-drop" onDragLeave={() => setDragging(false)}>
          <svg
            width="24"
            height="24"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="m16 6-8.414 8.586a2 2 0 0 0 2.829 2.829l8.414-8.586a4 4 0 1 0-5.657-5.657l-8.379 8.551a6 6 0 1 0 8.485 8.485l8.379-8.551" />
          </svg>
          <span>파일을 여기에 올려주세요</span>
        </div>
      )}
    </div>
  );
}
