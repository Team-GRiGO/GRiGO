import { RefObject, useEffect, useRef, useState } from "react";
import { Landing, Spec } from "@grigo/renderer";
import { ownerUrl, UNPUBLISH_READY } from "./api";

// 창업자 사이트의 공개 상태. edited는 공개한 뒤 고친 내용이 아직 반영되지 않은 것이고,
// new는 공개한 뒤 페이지를 새로 만든 것이다.
export type Release = "draft" | "live" | "edited" | "new" | "closed";

// 화면이 바뀐 것을 화면 읽기 프로그램도 알 수 있게 제목으로 옮긴다.
export function useTitle() {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => title.current?.focus({ preventScroll: true }), []);
  return title;
}

// 공개하기 전에 한 번 더 확인하는 화면. 여기서 다시 눌러야 공개한다.
export function PublishCheck({
  spec,
  address,
  release,
  busy,
  notice,
  collect,
  onCollect,
  onPublish,
  onBack,
  onTakeDown,
}: {
  spec: Spec;
  address: string;
  release: Release;
  busy: boolean;
  notice: string;
  // 방문 기록을 모을지
  collect: boolean;
  onCollect: (on: boolean) => void;
  onPublish: () => void;
  onBack: () => void;
  onTakeDown: () => void;
}) {
  const [checked, check] = useState(false);
  // 같은 페이지를 고쳐서 다시 공개할 때만 확인 목록을 생략한다. 새로 만든 페이지는 처음처럼 확인한다.
  const again = release === "edited",
    fresh = release === "new";
  const title = useTitle();
  return (
    <div className="g-pub">
      <h1 ref={title} tabIndex={-1}>
        {again
          ? "바뀐 내용을 다시 공개할까요?"
          : fresh
            ? "새 페이지를 공개할까요?"
            : "이대로 공개할까요?"}
      </h1>
      <p>
        {fresh
          ? "지금 공개 중인 페이지가 이 페이지로 바뀌어요."
          : "공개하면 주소를 아는 누구나 볼 수 있어요."}
      </p>
      <h2>공개할 화면</h2>
      <div className="g-pub-shot" inert>
        <Landing spec={spec} label="공개할 화면" />
      </div>
      <h2>사이트 주소</h2>
      <div className="g-pub-address">{address}</div>
      {!again && (
        <>
          <label className="g-switch">
            <span>
              <b>방문 기록 모으기</b>
              <small id="g-collect-why">
                몇 명이 왔고 어디까지 봤는지 분석에서 보여드려요.
                <br />
                이름이나 연락처는 모으지 않아요.
              </small>
            </span>
            <input
              type="checkbox"
              role="switch"
              aria-label="방문 기록 모으기"
              aria-describedby="g-collect-why"
              checked={collect}
              disabled={busy}
              onChange={(e) => onCollect(e.target.checked)}
            />
          </label>
          <h2>공개하기 전에 확인해 주세요</h2>
          <ul>
            <li>가격과 날짜가 맞나요?</li>
            <li>연락처와 장소가 맞나요?</li>
            <li>공개하면 안 되는 개인정보가 없나요?</li>
          </ul>
          <label>
            <input
              type="checkbox"
              checked={checked}
              disabled={busy}
              onChange={(e) => check(e.target.checked)}
            />
            내용을 모두 확인했어요
          </label>
        </>
      )}
      <div className="g-pub-acts">
        <button
          type="button"
          className="g-btn g-btn--xl g-btn--primary"
          disabled={busy || (!again && !checked)}
          onClick={onPublish}
        >
          {busy ? "공개 중…" : again ? "다시 공개하기" : "공개하기"}
        </button>
        <button
          type="button"
          className="g-btn g-btn--xl"
          disabled={busy}
          onClick={onBack}
        >
          더 고치기
        </button>
      </div>
      {notice && (
        <p className="g-pub-notice" role="status">
          {notice}
        </p>
      )}
      {(again || fresh) && (
        <div className="g-pub-down">
          <button type="button" disabled={busy} onClick={onTakeDown}>
            공개 내리기
          </button>
        </div>
      )}
    </div>
  );
}

export function PublishDone({
  address,
  url,
  collect,
  requestId,
  onBack,
}: {
  address: string;
  url: string;
  collect: boolean;
  // 새로고침한 뒤에는 알 수 없어 비어 있다.
  requestId?: string;
  onBack: () => void;
}) {
  const title = useTitle();
  return (
    <div className="g-pub g-pub--done">
      <h1 ref={title} tabIndex={-1}>
        사이트를 공개했어요
      </h1>
      <p>
        이제 주소를 알려주면 누구나 볼 수 있어요.
        {collect && (
          <>
            <br />
            방문 기록은 분석에서 볼 수 있어요.
          </>
        )}
      </p>
      <div className="g-pub-address">{address}</div>
      {requestId && <p className="g-pub-receipt">접수 번호 {requestId}</p>}
      <div className="g-pub-acts">
        <a
          className="g-btn g-btn--xl g-btn--primary"
          href={ownerUrl(url)}
          target="_blank"
          rel="noreferrer"
        >
          사이트 보기
        </a>
        <button type="button" className="g-btn g-btn--xl" onClick={onBack}>
          편집 화면으로 가기
        </button>
      </div>
    </div>
  );
}

// 공개를 내린 동안 미리보기 위에 보이는 안내. until은 바로 다시 열 수 있는 마지막 날이다.
export function ClosedNotice({ until }: { until: string }) {
  const day = new Date(until).toLocaleDateString("ko-KR", {
    month: "long",
    day: "numeric",
    timeZone: "Asia/Seoul",
  });
  return (
    <div className="g-closed" role="status">
      <b>공개를 내렸어요</b>
      {day}까지는 ‘다시 열기’로 바로 열 수 있어요.
      <br />그 뒤에는 공개하기를 눌러주세요.
    </div>
  );
}

// 공개 내리기 확인 팝업. 상단 버튼과 다시 공개 확인 화면에서 함께 연다.
export function TakeDown({
  pop,
  onTakeDown,
}: {
  pop: RefObject<HTMLDialogElement | null>;
  onTakeDown: () => Promise<void>;
}) {
  const [busy, lock] = useState(false),
    [failed, fail] = useState(false);
  async function run() {
    lock(true);
    fail(false);
    try {
      await onTakeDown();
      pop.current?.close();
    } catch {
      fail(true);
    } finally {
      lock(false);
    }
  }
  return (
    <dialog
      ref={pop}
      className="g-dialog"
      role="alertdialog"
      aria-labelledby="g-down-title"
      // 내리는 중에는 Esc로 닫지 않는다.
      onCancel={(e) => busy && e.preventDefault()}
      onClose={() => fail(false)}
    >
      <h2 id="g-down-title">공개를 내릴까요?</h2>
      <p>방문자에게는 점검 중 화면이 보여요.</p>
      <p className="g-dialog-box">
        <b>일주일 동안은 바로 다시 열 수 있어요.</b>
        <br />그 뒤에는 공개하기를 눌러주세요.
      </p>
      {failed && (
        <p className="g-dialog-error" role="alert">
          공개를 내리지 못했어요.
          <br />
          잠시 후 다시 눌러주세요.
        </p>
      )}
      <div className="g-dialog-btns">
        <button
          type="button"
          className="g-dialog-cancel"
          disabled={busy}
          onClick={() => pop.current?.close()}
        >
          취소
        </button>
        <button
          type="button"
          className="g-dialog-danger"
          disabled={!UNPUBLISH_READY || busy}
          onClick={run}
        >
          {busy ? "내리는 중…" : "공개 내리기"}
        </button>
      </div>
    </dialog>
  );
}
