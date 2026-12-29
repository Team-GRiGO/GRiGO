import { useEffect, useRef, useState } from "react";
import { Landing } from "@grigo/renderer";
import { ownerUrl, type Proposal, type Report } from "./api";
import { Star } from "./logo";
import { changesOf, nameOfSite, pitchOf, versionsOf } from "./proposal";
import { useTitle } from "./publish";

type Side = "current" | "candidate";
const SIDES: Side[] = ["current", "candidate"];

// 두 화면을 같은 자리에 겹쳐 두어 바꿔도 높이가 움직이지 않는다.
function Pages({ proposal, side }: { proposal: Proposal; side: Side }) {
  return SIDES.map((s, i) => (
    <div key={s} data-off={s !== side || undefined} inert>
      <Landing spec={proposal[s]} label={versionsOf(proposal)?.[i] ?? ""} />
    </div>
  ));
}

function Toggle({
  side,
  applied,
  onSide,
}: {
  side: Side;
  applied: boolean;
  onSide: (side: Side) => void;
}) {
  // 적용한 뒤에는 개선 시안이 지금 화면이 되므로 이름을 바꾼다.
  const names = applied ? ["바꾸기 전", "바꾼 뒤"] : ["지금 화면", "개선 시안"];
  return (
    <div className="g-seg" role="group" aria-label="볼 화면">
      {SIDES.map((s, i) => (
        <button
          key={s}
          type="button"
          aria-pressed={s === side}
          onClick={() => onSide(s)}
        >
          {names[i]}
        </button>
      ))}
    </div>
  );
}

// 개선 시안을 지금 화면과 번갈아 보고 적용하는 화면
export function Compare({
  proposal,
  report,
  busy,
  notice,
  appliedUrl,
  onApply,
  onBack,
}: {
  proposal: Proposal;
  report: Report;
  busy: boolean;
  // 적용하지 못했거나 아직 확인하지 못했을 때의 안내
  notice: string;
  // 적용이 끝났을 때만 있는 공개 페이지 주소
  appliedUrl?: string;
  onApply: () => void;
  onBack: () => void;
}) {
  const [side, show] = useState<Side>("candidate"),
    [big, setBig] = useState(false);
  const title = useTitle();
  const applied = !!appliedUrl;
  useEffect(() => {
    if (applied) show("candidate");
  }, [applied]);
  const pitch = pitchOf(proposal, report),
    name = nameOfSite(proposal.current),
    version = versionsOf(proposal)?.[1],
    changes = changesOf(proposal.current, proposal.candidate);
  // 번호를 알면 번호로, 모르면 "개선 시안"으로 부른다.
  const called = version ? version + "를" : "개선 시안을";
  const toggle = <Toggle side={side} applied={applied} onSide={show} />;
  return (
    <div className="g-compare">
      <button
        className="g-compare-back"
        type="button"
        disabled={busy}
        onClick={onBack}
      >
        ← 분석으로 돌아가기
      </button>
      <h1 ref={title} tabIndex={-1}>
        {pitch.title}
      </h1>
      <p className="g-compare-from">
        {name}, {proposal.prepared === false ? "AI가 만든" : "미리 준비한"} 개선
        시안
      </p>
      <div className="g-compare-box">
        <Star />
        <div>
          <h2>{pitch.reason}</h2>
          <p>
            {pitch.about}
            <br />
            효과는 적용한 뒤에 확인할 수 있어요.
          </p>
        </div>
      </div>
      <section>
        <h2>개선 시안을 확인해 보세요</h2>
        <p>
          휴대폰 크기로 보여드려요.
          <br />
          지금 화면과 번갈아 보면서 비교할 수 있어요.
        </p>
        <div className="g-compare-card">
          <div className="g-compare-bar">
            <button
              className="g-btn"
              type="button"
              onClick={() => setBig(true)}
            >
              크게 보기
            </button>
            {toggle}
          </div>
          <div className="g-compare-page">
            <Pages proposal={proposal} side={side} />
          </div>
        </div>
      </section>
      <section>
        <h2>무엇이 바뀌나요?</h2>
        {changes.length === 1 && changes[0].name === "제목" && (
          <p>
            제목만 바뀌고 나머지는 그대로예요.
            <br />
            PC에서도 같은 제목으로 보여요.
          </p>
        )}
        <ul>
          {changes.map((c, i) => (
            <li key={i}>
              <span>{c.name}</span>
              <span>{c.from}</span>
              <span role="img" aria-label="바뀐 뒤">
                →
              </span>
              <b>{c.to}</b>
            </li>
          ))}
        </ul>
      </section>
      <div className="g-compare-box g-compare-apply">
        <div role="status">
          <h2>
            {applied
              ? called + " 적용했어요"
              : busy
                ? called + " 적용하고 있어요"
                : `개선 시안${version ? `(${version})` : ""}을 적용할까요?`}
          </h2>
          <p className={notice ? "g-compare-notice" : undefined}>
            {notice ||
              (applied
                ? "같은 주소에서 바뀐 화면을 볼 수 있어요."
                : busy
                  ? "적용이 끝날 때까지 공개 페이지는 그대로예요."
                  : name + "의 공개 페이지가 바로 바뀌어요.")}
          </p>
        </div>
        {applied ? (
          <a
            className="g-btn g-btn--primary g-btn--lg"
            href={appliedUrl && ownerUrl(appliedUrl)}
            target="_blank"
            rel="noreferrer"
          >
            공개 페이지 보기
          </a>
        ) : (
          <button
            className="g-btn g-btn--primary g-btn--lg"
            type="button"
            disabled={busy}
            onClick={onApply}
          >
            {busy ? "적용하는 중…" : (version ?? "개선 시안") + " 적용"}
          </button>
        )}
      </div>
      {big && (
        <Big onClose={() => setBig(false)}>
          <div className="g-compare-bar">
            {toggle}
            <form method="dialog">
              <button className="g-plus" aria-label="닫기">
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
                  <path d="M18 6 6 18M6 6l12 12" />
                </svg>
              </button>
            </form>
          </div>
          <div
            className="g-compare-page"
            role="region"
            aria-label="페이지 내용"
            tabIndex={0}
          >
            <Pages proposal={proposal} side={side} />
          </div>
        </Big>
      )}
    </div>
  );
}

// 화면 가운데에 크게 보는 창. 바깥을 눌러도 닫힌다.
function Big({
  children,
  onClose,
}: {
  children: React.ReactNode;
  onClose: () => void;
}) {
  const box = useRef<HTMLDialogElement>(null);
  useEffect(() => box.current?.showModal(), []);
  return (
    <dialog
      ref={box}
      className="g-compare-big"
      aria-label="크게 보기"
      onClose={onClose}
      onClick={(e) => {
        if (e.target === e.currentTarget) e.currentTarget.close();
      }}
    >
      {children}
    </dialog>
  );
}
