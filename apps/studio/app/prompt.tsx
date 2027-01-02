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
import { CLOSE, Icon } from "./icons";
import { LIMIT } from "./questions";
import { attachmentIdentity } from "./attachment-identity";

const hasFiles = (data: DataTransfer | null) =>
  !!data && Array.from(data.types).includes("Files");
// Preserve distinct selections even when name, size and timestamp match.
const mergeFiles = (...groups: File[][]) => [...new Set(groups.flat())];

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
        <Icon size={12} d={CLOSE} />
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
  sent = 0,
  restored,
  onRestored,
  busy,
  onStop,
  stopLabel,
  onBlocked,
  attachable = true,
  typer,
  onFocusChange,
  input,
  about,
  onAboutClear,
  picks = [],
  onUnpick,
  children,
}: {
  label: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
  // files는 첨부한 파일 목록이다. 보내지 않았으면 false를 돌려준다. 그때는 첨부를 남긴다.
  onSend: (files: File[]) => boolean;
  // 팝업에서 확인한 뒤 보낸 횟수. 늘면 첨부를 비운다.
  sent?: number;
  // 실패·중지 후 입력창에 되돌려놓을 첨부 파일
  restored?: { seq: number; files: File[] };
  onRestored?: () => void;
  busy: boolean;
  // 있으면 보내기 자리에 멈추기를 보여준다.
  onStop?: () => void;
  stopLabel?: string;
  // 있으면 입력을 막고 대신 부른다. 로그인 전 첫 화면에서 쓴다.
  onBlocked?: () => void;
  // false면 파일을 받지 않는다. 로그인 상태를 확인하는 첫 화면에서 쓴다.
  attachable?: boolean;
  typer?: ReactNode;
  onFocusChange?: (focused: boolean) => void;
  input?: RefObject<HTMLTextAreaElement | null>;
  // 미리보기에서 고른 요소의 종류(제목, 버튼, 글)
  about?: string;
  onAboutClear?: () => void;
  // 섹션 안에서 고른 것마다 하나씩. 있으면 about 대신 보여준다.
  picks?: { name: string; label: string }[];
  onUnpick?: (name: string) => void;
  children?: ReactNode;
}) {
  const [files, setFiles] = useState<File[]>([]),
    [dragging, setDragging] = useState(false);
  const picker = useRef<HTMLInputElement>(null),
    list = useRef<HTMLUListElement>(null),
    count = useRef(0),
    fileKey = useRef(attachmentIdentity());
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
    setFiles((now) => mergeFiles(now, picked));
  }
  useEffect(() => setFiles([]), [sent]);
  useEffect(() => {
    if (!restored?.seq || !restored.files.length) return;
    setFiles((now) => mergeFiles(restored.files, now));
    onRestored?.();
  }, [restored, onRestored]);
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
    else if (attachable) attach(Array.from(e.dataTransfer.files));
  }
  function send() {
    if (!busy && onSend(files)) setFiles([]);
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
        if (!onBlocked && attachable && hasFiles(e.dataTransfer))
          setDragging(true);
      }}
      onDrop={onDrop}
    >
      {picks.length > 0 ? (
        <ul className="g-files g-picks" aria-label="요청할 부분">
          {picks.map((p) => (
            <Chip
              key={p.name}
              name={p.label}
              picked
              onRemove={() => onUnpick?.(p.name)}
            />
          ))}
        </ul>
      ) : (
        about && (
          <ul className="g-files" aria-label="요청할 부분">
            <Chip name={about} picked onRemove={() => onAboutClear?.()} />
          </ul>
        )
      )}
      {files.length > 0 && (
        <ul ref={list} className="g-files" aria-label="첨부한 파일">
          {files.map((f) => (
            <Chip
              key={fileKey.current("prompt", f)}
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
          maxLength={LIMIT}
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
            disabled={!attachable}
            onClick={() => picker.current?.click()}
          >
            <Icon d="M12 5v14M5 12h14" />
          </button>
          {children}
        </div>
        <button
          className={"g-send" + (onStop ? " g-send--stop" : "")}
          type="button"
          aria-label={onStop ? stopLabel : "보내기"}
          disabled={busy && !onStop}
          onClick={(e) => {
            // 보내기와 멈추기가 같은 자리에서 바뀐다. 두 번 눌러도 처음 누른 것만 따른다.
            if (e.detail > 1) return;
            if (onStop) onStop();
            else send();
          }}
        >
          {onStop ? (
            <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
              <rect width="12" height="12" rx="2.5" fill="currentColor" />
            </svg>
          ) : (
            <Icon size={16} weight={2.6} d="M12 19V5M5 12l7-7 7 7" />
          )}
        </button>
      </div>
      {dragging && (
        <div className="g-drop" onDragLeave={() => setDragging(false)}>
          <Icon
            size={24}
            weight={2}
            d="m16 6-8.414 8.586a2 2 0 0 0 2.829 2.829l8.414-8.586a4 4 0 1 0-5.657-5.657l-8.379 8.551a6 6 0 1 0 8.485 8.485l8.379-8.551"
          />
          <span>파일을 여기에 올려주세요</span>
        </div>
      )}
    </div>
  );
}
