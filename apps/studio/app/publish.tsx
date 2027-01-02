import { RefObject, useEffect, useMemo, useRef, useState } from "react";
import { Landing, Spec } from "@grigo/renderer";
import {
  ownerUrl,
  addressOf,
  PublicationUnknown,
  checkDomain,
  isOpen,
  domains,
  namedAddress,
  validSlug,
  domainPublishing,
  siteModules,
  type ExtraPage,
  type ModuleState,
} from "./api";
import { opens } from "./forms";
import { nameOfSite } from "./proposal";
import { Confirm } from "./confirm";
import { ModuleList, moduleName } from "./modules";
import type { Release } from "./release";
import { sharedFrame } from "./shared-frame";
import styles from "./page-links.module.css";

const staticPublish = process.env.NEXT_PUBLIC_STATIC_PUBLISH === "1";

// 화면이 바뀐 것을 화면 읽기 프로그램도 알 수 있게 제목으로 옮긴다.
export function useTitle() {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => title.current?.focus({ preventScroll: true }), []);
  return title;
}

// 공개하기 전에 한 번 더 확인하는 화면. 여기서 다시 눌러야 공개한다.
export function PublishCheck({
  site,
  localPages,
  pages,
  spec,
  address,
  release,
  busy,
  notice,
  collect,
  onCollect,
  saving,
  onPublish,
  onForm,
  onBooking,
  onBack,
  onTakeDown,
}: {
  site: string;
  localPages?: boolean;
  pages: ExtraPage[];
  spec?: Spec;
  address: string;
  release: Release;
  busy: boolean;
  notice: string;
  // 방문 기록을 모을지
  collect: boolean;
  onCollect: (on: boolean) => void;
  // 방문 기록 설정을 저장하는 중. 끈 것이 저장되기 전에 공개하지 않는다.
  saving: boolean;
  onPublish: (slug?: string) => void;
  onForm: () => void;
  onBooking: () => void;
  onBack: () => void;
  onTakeDown: () => void;
}) {
  const [checked, check] = useState(false);
  const [preview, selectPreview] = useState("");
  const selected = pages.find((page) => page.path === preview);
  const visible = useMemo(() => selected && spec ? sharedFrame(spec, selected) : spec, [selected, spec]);
  const [input, setInput] = useState<string>();
  const [attempt, retry] = useState(0);
  const [current, setCurrent] = useState<string>();
  const [probe, setProbe] = useState<{
    slug: string;
    available: boolean;
    message: string;
    failed?: boolean;
  }>({ slug: "", available: false, message: "" });
  const slug = input ?? current ?? "";
  const reopening = release === "closed";
  useEffect(() => {
    if (!domainPublishing) return;
    let active = true;
    domains(site)
      .then(({ primary }) => {
        if (active) setCurrent(primary ?? "");
      })
      .catch(() => {
        if (active)
          setProbe({
            slug: "",
            available: false,
            failed: true,
            message: "기존 주소를 확인하지 못했어요.",
          });
      });
    return () => {
      active = false;
    };
  }, [site, attempt]);
  useEffect(() => {
    if (!domainPublishing || !validSlug(slug) || current === undefined) return;
    let active = true;
    const timer = setTimeout(async () => {
      try {
        const result = await checkDomain(site, slug);
        if (active)
          setProbe({
            slug,
            available: result.available,
            message: result.available
              ? slug === current
                ? "현재 사용하는 주소입니다."
                : "사용할 수 있는 주소입니다."
              : result.reason === "taken"
                ? "이미 사용 중인 주소입니다."
                : result.reason === "limit"
                  ? "사이트당 주소는 5개까지 사용할 수 있어요. 기존 주소를 선택해 주세요."
                  : "이 주소는 사용할 수 없어요.",
          });
      } catch {
        if (active)
          setProbe({
            slug,
            available: false,
            failed: true,
            message: "주소 확인에 실패했어요.",
          });
      }
    }, 300);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [slug, site, current, attempt]);
  const available =
    !domainPublishing || (slug === probe.slug && probe.available);
  const problem = probe.slug === slug && probe.failed;
  // 안내는 버튼 아래에 생겨 좁은 화면에서는 가려진다. 가려졌을 때만 보이는 곳까지 내린다.
  const said = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (notice) said.current?.scrollIntoView({ block: "nearest" });
  }, [notice]);
  // 같은 페이지를 고쳐서 다시 공개할 때만 확인 목록을 생략한다. 새로 만든 페이지는 처음처럼 확인한다.
  const again = release === "edited",
    fresh = release === "new";
  const title = useTitle();
  // 알리기만 하고 막지 않는다. 섹션 페이지의 첫 화면은 신청 버튼을 뺄 수 없다.
  // 예약을 받는 사이트에서는 신청 버튼이 예약 창을 연다. 이름.grigo.site 주소에는 로그인이 없어 열지 못한다.
  const [booking, setBooking] = useState(false);
  useEffect(() => {
    isOpen(site, "booking").then(setBooking, () => {});
  }, [site]);
  // 템플릿에 꼭 필요한 기능. 불러오지 못하면 막지 않는다. 공개할 때 서버가 다시 확인한다.
  const [modules, setModules] = useState<ModuleState[]>([]);
  useEffect(() => {
    siteModules(site).then(setModules, () => {});
  }, [site]);
  // 방금 넣거나 지운 폼은 아직 저장 중일 수 있어 서버의 초안 대신 지금 화면을 따른다.
  const needs = reopening ? [] : modules.map((m): ModuleState => {
    if (m.id !== "forms" || m.state === "unsupported") return m;
    const missing: ModuleState["missing"] = m.missing.filter((what) => what !== "form");
    if (!spec?.form) missing.unshift("form");
    return { ...m, missing, state: missing.length ? "setup" : "ready" };
  });
  const unmet = needs.some((m) => m.state !== "ready");
  const formless =
    !needs.some((m) => m.id === "forms") &&
    (domainPublishing || !booking) && !reopening && !!spec && !spec.form && [spec, ...pages.map((p) => p.spec)].some(opens);
  return (
    <div className="g-pub">
      <h1 ref={title} tabIndex={-1}>
        {reopening
          ? "마지막 공개본을 다시 열까요?"
          : again
            ? "바뀐 내용을 다시 공개할까요?"
            : fresh
              ? "새 페이지를 공개할까요?"
              : "이대로 공개할까요?"}
      </h1>
      <p>
        {reopening
          ? "마지막으로 공개한 버전을 엽니다. 이후에 수정한 초안은 공개되지 않아요."
          : fresh
            ? "지금 공개 중인 페이지가 이 페이지로 바뀌어요."
            : localPages
              ? "이 컴퓨터의 방문자 화면에서 확인할 수 있어요. 새 도메인은 등록하지 않아요."
              : "공개하면 주소를 아는 누구나 볼 수 있어요."}
      </p>
      <h2>{spec ? nameOfSite(spec) : "내 사이트"}</h2>
      {!reopening && visible && (
        <>
          {pages.some((page) => page.pageId) ? (
            <div className={styles.preview}>
              <label htmlFor="preview-page">미리 볼 페이지</label>
              <select id="preview-page" value={preview} onChange={(e) => selectPreview(e.target.value)}>
                <option value="">메인 페이지</option>
                {pages.map((page) => <option key={page.path} value={page.path}>
                  {page.title} (/{page.path})
                </option>)}
              </select>
            </div>
          ) : <p>{["메인 페이지", ...pages.map((item) => item.title)].join(" · ")}</p>}
          <div className="g-pub-shot" inert>
            <Landing key={preview} spec={visible} label="공개할 화면" />
          </div>
        </>
      )}
      <h2>사이트 주소</h2>
      {domainPublishing ? (
        <>
          <label className="domain-name">
            <input
              aria-label="희망 주소"
              aria-describedby="domain-status"
              value={slug}
              autoCapitalize="none"
              maxLength={63}
              autoComplete="off"
              spellCheck={false}
              placeholder="my-site"
              disabled={busy || current === undefined}
              onChange={(event) => {
                setInput(event.target.value.trim().toLowerCase());
                check(false);
                setProbe({ slug: "", available: false, message: "" });
              }}
            />
            <span>.grigo.site</span>
          </label>
          <div
            role="status"
            id="domain-status"
            className="domain-feedback"
            data-valid={available}
          >
            {problem ? (
              <>
                {probe.message}{" "}
                <button type="button" onClick={() => retry((n) => n + 1)}>
                  다시 확인
                </button>
              </>
            ) : current === undefined ? (
              "주소를 불러오는 중…"
            ) : !slug ? (
              "영문 소문자, 숫자, 중간 하이픈으로 입력하세요."
            ) : !validSlug(slug) ? (
              "주소 형식을 확인해 주세요. 최대 63자까지 사용할 수 있어요."
            ) : probe.slug === slug ? (
              probe.message
            ) : (
              "사용 가능한 주소인지 확인 중…"
            )}
          </div>
          {available && (
            <div className="g-pub-address">{namedAddress(slug)}</div>
          )}
          <p>
            신청 접수를 켜면 이 주소의 신청 폼으로 받을 수 있어요. 접수용 주소도 사용할 수 있어요.{" "}
            <a href={addressOf(site)} target="_blank" rel="noopener noreferrer">{addressOf(site)}</a>
          </p>
          {booking && <p>예약은 접수용 주소에서만 받을 수 있어요.</p>}
          {current && current !== slug && (
            <p>기존 주소 {current}.grigo.site도 계속 연결됩니다.</p>
          )}
        </>
      ) : (
        <div className="g-pub-address">{address}</div>
      )}
      {!again && !reopening && (
        <>
          {!staticPublish && (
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
          )}
          <h2>공개하기 전에 확인해 주세요</h2>
          <ul>
            <li>가격과 날짜가 맞나요?</li>
            <li>연락처와 장소가 맞나요?</li>
            {/* AI가 첫 생성 때 후기를 예시로 채울 수 있다. 막지 않고 한 번 더 보게 한다(2026-12-29). */}
            <li>후기가 있다면 실제로 받은 후기인가요?</li>
            {spec?.form && <li>신청 폼의 항목과 수집 목적이 맞나요?</li>}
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
      {unmet && (
        <div className="g-pub-form" role="status">
          <p>이 템플릿에 필요한 기능이 모두 준비되어야 공개할 수 있어요.</p>
          <ModuleList
            modules={needs}
            setup={(m) => (m.missing.includes("form") ? "신청 폼을 만들어 주세요" : "꺼져 있어요")}
            action={(m) => (
              <button
                type="button"
                className="g-btn"
                disabled={busy}
                aria-label={`${moduleName(m.id)} 설정하기`}
                onClick={m.id === "forms" ? onForm : onBooking}
              >
                설정하기
              </button>
            )}
          />
          {needs.some((m) => m.state === "unsupported") && (
            <p>지금은 쓸 수 없는 기능이 있어요. 마켓에서 다른 템플릿을 고르거나 새 페이지를 만들어 주세요.</p>
          )}
        </div>
      )}
      {formless && (
        <div className="g-pub-form" role="status">
          <p>
            신청 버튼이 있지만 신청 폼이 없어요. 이대로 공개하면 버튼을 눌러도 신청할 수 없어요.
          </p>
          <button type="button" className="g-btn" disabled={busy} onClick={onForm}>
            신청 폼 만들기
          </button>
        </div>
      )}
      <div className="g-pub-acts">
        <button
          type="button"
          className="g-btn g-btn--xl g-btn--primary"
          disabled={
            busy || saving || unmet || !available || (!again && !reopening && !checked)
          }
          onClick={() => onPublish(domainPublishing ? slug : undefined)}
        >
          {busy
            ? "공개 중…"
            : reopening
              ? "다시 열기"
              : again
                ? "다시 공개하기"
                : "공개하기"}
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
      {busy && domainPublishing && (
        <p aria-live="polite">
          페이지와 필수 파일을 확인하고 있어요. 완료되면 접속 주소가 표시됩니다.
        </p>
      )}
      {notice && (
        <p ref={said} className="g-pub-notice" role="status">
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
  localPages,
  url,
  collect,
  requestId,
  onBack,
}: {
  address: string;
  localPages?: boolean;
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
        {localPages ? "이 컴퓨터에서 ‘사이트 보기’를 눌러 확인하세요." : "이제 주소를 알려주면 누구나 볼 수 있어요."}
        {domainPublishing && (
          <>
            <br />새 주소는 DNS 반영까지 시간이 걸릴 수 있어요.
          </>
        )}
        {!staticPublish && collect && (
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
    [failure, fail] = useState("");
  async function run() {
    lock(true);
    fail("");
    try {
      await onTakeDown();
      pop.current?.close();
    } catch (e) {
      fail(
        e instanceof PublicationUnknown
          ? e.message
          : "공개를 내리지 못했어요. 잠시 후 다시 눌러주세요.",
      );
    } finally {
      lock(false);
    }
  }
  return (
    <Confirm
      pop={pop}
      title="공개를 내릴까요?"
      action={busy ? "내리는 중…" : "공개 내리기"}
      onAction={run}
      busy={busy}
      onClose={() => fail("")}
    >
      <p>
        {staticPublish
          ? "공개를 내리면 방문자가 이 주소로 사이트를 열 수 없어요."
          : "방문자에게는 점검 중 화면이 보여요."}
      </p>
      <p className="g-dialog-box">
        <b>일주일 동안은 바로 다시 열 수 있어요.</b>
        <br />그 뒤에는 공개하기를 눌러주세요.
      </p>
      {failure && (
        <p className="g-dialog-error" role="alert">
          {failure}
        </p>
      )}
    </Confirm>
  );
}
