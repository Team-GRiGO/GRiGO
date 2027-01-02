"use client";

import { useRef, useState } from "react";
import { addressOf, control } from "./api";
import "./trial-connections.css";

type Place = { state: "connected" | "offline" | "off"; address: string };
type PageInfo = {
  title: string;
  path: string;
  releaseId: string;
  description: string;
  canonical: string;
  listed: boolean;
  reviewRequired?: boolean;
  head: string;
};
const channels = {
  email: ["메일", "발신 주소와 수신 주소"],
  sms: ["문자", "발신 번호와 사용 한도"],
  kakao: ["알림톡", "사업자 채널과 발송 문구"],
};
const engines = { google: "Google", naver: "네이버", daum: "다음" };
const searchStates = {
  off: "소유 확인 전",
  verified: "소유 확인됨",
  submitted: "사이트맵 제출됨",
  requested: "직접 신청 접수됨",
};
type Provider = keyof typeof engines;
type Channel = keyof typeof channels;
type Dashboard = {
  connection: {
    state: "off" | "pending" | "expired" | "verified";
    channel?: Channel;
    code?: string;
  };
  outbox: { waiting: number; unknown: number; sent: number };
  address: Place | null;
  search: {
    revision: string;
    pages: PageInfo[];
    sitemap: string;
    providers: Record<
      Provider,
      {
        state: keyof typeof searchStates;
        method: "manual" | "sitemap";
        indexed: null;
      }
    >;
  };
};
type RequestChange = (
  route: string,
  body?: object,
  success?: string | ((result: Dashboard) => string),
  key?: string,
) => Promise<boolean>;
const errors: Record<string, string> = {
  UNCONFIRMED_CHANNEL:
    "발신 확인이 필요해요. 시험 코드와 유효 시간을 확인하세요.",
  VERIFY_FIRST: "먼저 사이트 소유 확인을 마치세요.",
  PAGE_CHANGED: "공개본이나 검색 정보가 바뀌었어요. 새로고침 후 확인하세요.",
  PROVIDER_UNAVAILABLE:
    "제공자 오류로 반영되지 않았어요. 장애 시험을 끄고 다시 시도하세요.",
  PUBLISHED_PAGE_REQUIRED: "검색에 포함할 페이지가 필요해요.",
};

export function TrialConnections({ site }: { site: string }) {
  const [open, show] = useState(false);
  const [busy, wait] = useState(false);
  const [data, set] = useState<Dashboard>();
  const [note, tell] = useState("");
  const [failed, fail] = useState(false);
  const running = useRef(false);
  const request: RequestChange = async (route, body, success, key) => {
    if (running.current) return false;
    running.current = true;
    wait(true);
    tell("");
    fail(false);
    try {
      const r = await fetch(
        control() +
          "/v1/sites/" +
          encodeURIComponent(site) +
          "/trial-connections" +
          route,
        {
          method: body ? "POST" : "GET",
          credentials: "include",
          cache: "no-store",
          signal: AbortSignal.timeout(12000),
          headers: body
            ? {
                "Content-Type": "application/json",
                ...(key ? { "Idempotency-Key": key } : {}),
              }
            : {},
          body: body && JSON.stringify(body),
        },
      );
      const v = await r.json();
      if (!r.ok) {
        fail(true);
        tell(
          errors[v.detail] ||
            "입력한 값과 연결 상태를 확인한 뒤 다시 시도하세요.",
        );
        return false;
      }
      set(v);
      tell(typeof success === "function" ? success(v) : success || "");
      return true;
    } catch {
      fail(true);
      tell("결과를 받지 못했어요. 연결 상태를 새로고침하세요.");
      return false;
    } finally {
      running.current = false;
      wait(false);
    }
  };
  const home = addressOf(site.replace(/^founder-/, "")) + "&connections=trial";
  return (
    <section className="g-connections" aria-label="외부 서비스 연결 시험">
      <button
        type="button"
        className="conn-heading"
        disabled={busy}
        aria-expanded={open}
        onClick={() => {
          show(!open);
          if (!open) void request("");
        }}
      >
        <span>알림 · 지도 · 검색</span>
        <span>{open ? "접기" : "시험 연결"}</span>
      </button>
      {open && (
        <div className="conn-body" aria-busy={busy}>
          <div className="conn-row">
            <span className="conn-test">테스트</span>
            <button
              className="g-btn"
              type="button"
              disabled={busy}
              onClick={() => request("")}
            >
              연결 상태 새로고침
            </button>
          </div>
          <p>
            가상 채널과 주소로 연습해요. 외부 발송이나 검색 등록은 일어나지
            않아요.
          </p>
          {note && <p role={failed ? "alert" : "status"}>{note}</p>}
          {data && (
            <fieldset disabled={busy}>
              <Delivery info={data} request={request} />
              <Location address={data.address} home={home} request={request} />
              <Search info={data.search} request={request} />
            </fieldset>
          )}
        </div>
      )}
    </section>
  );
}

function Delivery({
  info,
  request,
}: {
  info: Dashboard;
  request: RequestChange;
}) {
  const [channel, choose] = useState<Channel>(
    info.connection.channel || "email",
  );
  const [consent, agree] = useState(false);
  const [code, type] = useState("");
  const [scenario, scenarioOf] = useState("ok");
  const key = useRef<{ body: string; id: string } | null>(null);
  const { connection: cfg, outbox: q } = info;
  const verified = cfg.state === "verified";
  const trial = async (sample: boolean) => {
    const body = JSON.stringify({ sample, scenario });
    const k = key.current?.body === body ? key.current.id : crypto.randomUUID();
    key.current = { body, id: k };
    if (
      await request(
        "/deliver",
        { sample, scenario },
        ({ outbox }) => {
          if (outbox.unknown > 0)
            return "응답 확인이 필요해요. 대기·결과 재확인을 누르세요.";
          if (outbox.waiting > 0)
            return "알림이 대기 중이에요. 정상으로 바꾸고 대기·결과 재확인을 누르세요.";
          return `시험 발송 ${outbox.sent}건을 확인했어요. 대기 중인 알림이 없어요.`;
        },
        k,
      )
    ) {
      key.current = null;
    }
  };
  return (
    <section>
      <h3>접수 알림</h3>
      {verified && cfg.channel ? (
        <>
          <p>
            <b>{channels[cfg.channel][0]} 확인 완료</b> · 연결한 뒤 들어온
            내역만 처리해요.
          </p>
          <div className="conn-stats" role="status">
            <span>
              대기 <b>{q.waiting}</b>
            </span>
            <span>
              확인 필요 <b>{q.unknown}</b>
            </span>
            <span>
              시험 발송 <b>{q.sent}</b>
            </span>
          </div>
          <label>
            알림 시험 상황
            <select
              value={scenario}
              onChange={(e) => scenarioOf(e.target.value)}
            >
              <option value="ok">정상</option>
              <option value="offline">제공자 장애</option>
              <option value="lost">발송 후 응답 유실</option>
            </select>
          </label>
          <div className="conn-row">
            <button
              type="button"
              className="g-btn g-btn--primary"
              onClick={() => trial(true)}
            >
              예시 알림 한 건
            </button>
            <button
              type="button"
              className="g-btn"
              onClick={() => trial(false)}
            >
              대기·결과 재확인
            </button>
            <button
              type="button"
              className="g-btn"
              onClick={async () => {
                if (
                  await request("/disconnect", {}, "알림 연결을 해제했어요.")
                ) {
                  key.current = null;
                  agree(false);
                  type("");
                }
              }}
            >
              알림 연결 해제
            </button>
          </div>
        </>
      ) : (
        <>
          {cfg.state === "expired" && (
            <p>시험 코드가 만료됐어요. 새 코드를 받아 주세요.</p>
          )}
          <label>
            발신 채널
            <select
              value={channel}
              onChange={(e) => {
                choose(e.target.value as Channel);
                agree(false);
                type("");
              }}
            >
              {(Object.keys(channels) as Channel[]).map((c) => (
                <option key={c} value={c}>
                  {channels[c][0]}
                </option>
              ))}
            </select>
          </label>
          <label className="conn-check">
            <input
              type="checkbox"
              checked={consent}
              onChange={(e) => agree(e.target.checked)}
            />
            {channels[channel][1]} 확인을 연습할게요
          </label>
          <button
            type="button"
            className="g-btn"
            disabled={!consent}
            onClick={() => {
              type("");
              void request("/challenge", { channel, consent });
            }}
          >
            시험 코드 받기
          </button>
          {cfg.code && cfg.channel === channel && (
            <>
              <p>
                시험 전용 코드 <b>{cfg.code}</b> · 5분 안에 입력하세요.
              </p>
              <div className="conn-row">
                <label>
                  확인 코드
                  <input
                    inputMode="numeric"
                    autoComplete="off"
                    value={code}
                    maxLength={6}
                    onChange={(e) => type(e.target.value)}
                  />
                </label>
                <button
                  type="button"
                  className="g-btn g-btn--primary"
                  disabled={!consent || !/^\d{6}$/.test(code)}
                  onClick={() =>
                    request("/verify", { code }, "시험 채널 연결을 확인했어요.")
                  }
                >
                  발신 확인
                </button>
              </div>
            </>
          )}
        </>
      )}
    </section>
  );
}

function Location({
  address,
  home,
  request,
}: {
  address: Place | null;
  home: string;
  request: RequestChange;
}) {
  const [value, edit] = useState(address?.address || "상상시 예시로 21");
  const [mode, modeOf] = useState<Place["state"]>(
    address?.state || "connected",
  );
  return (
    <section>
      <h3>지도와 주소</h3>
      <label>
        시험 주소
        <input
          value={value}
          maxLength={160}
          onChange={(e) => edit(e.target.value)}
        />
      </label>
      <label>
        지도 연결 상태
        <select
          value={mode}
          onChange={(e) => modeOf(e.target.value as Place["state"])}
        >
          <option value="connected">예시 약도 표시</option>
          <option value="offline">지도 장애</option>
          <option value="off">주소만 표시</option>
        </select>
      </label>
      <div className="conn-row">
        <button
          type="button"
          className="g-btn"
          disabled={!value.trim()}
          onClick={() =>
            request(
              "/address",
              { address: value, state: mode },
              "시험 주소를 저장했어요.",
            )
          }
        >
          주소 저장
        </button>
        {address && (
          <a target="_blank" rel="noopener noreferrer" href={home}>
            방문자 화면에서 확인 ↗
          </a>
        )}
      </div>
      {address && (
        <p>
          {address.state === "connected" ? "예시 약도와 주소" : "주소만 표시"} ·{" "}
          {address.address}
        </p>
      )}
    </section>
  );
}

function Search({
  info,
  request,
}: {
  info: Dashboard["search"];
  request: RequestChange;
}) {
  const [provider, pick] = useState<Provider>("google");
  const [outage, simulate] = useState(false);
  const state = info.providers[provider];
  const run = (action: string) =>
    request("/search", { provider, action, revision: info.revision, outage });
  return (
    <section>
      <h3>검색 등록</h3>
      {info.pages.length === 0 ? (
        <p>사이트를 먼저 공개하면 페이지별 검색 정보를 확인할 수 있어요.</p>
      ) : (
        <>
          <p>공개된 페이지만 표시해요. 주소는 .test로 끝나는 시험용이에요.</p>
          {info.pages.map((page) => (
            <PageEditor
              key={[
                page.path,
                page.releaseId,
                page.title,
                page.description,
                page.listed,
                page.reviewRequired,
              ].join("|")}
              page={page}
              request={request}
            />
          ))}
          <details>
            <summary>사이트맵 보기</summary>
            <pre>{info.sitemap}</pre>
          </details>
          <label>
            검색 서비스
            <select
              value={provider}
              onChange={(e) => pick(e.target.value as Provider)}
            >
              {(Object.keys(engines) as Provider[]).map((p) => (
                <option key={p} value={p}>
                  {engines[p]}
                </option>
              ))}
            </select>
          </label>
          <p role="status">
            <b>{searchStates[state.state]}</b> · 검색 노출 미확인
          </p>
          <p>
            {state.method === "manual"
              ? "직접 신청한 뒤 제공자의 심사를 기다려요."
              : "소유 확인 후 사이트맵을 제출해요."}
          </p>
          <label className="conn-check">
            <input
              type="checkbox"
              checked={outage}
              onChange={(e) => simulate(e.target.checked)}
            />
            검색 제공자 장애 시험
          </label>
          <div className="conn-row">
            {state.state === "off" ? (
              <button
                type="button"
                className="g-btn"
                onClick={() => run("verify")}
              >
                시험 소유 확인
              </button>
            ) : (
              <>
                <button
                  type="button"
                  className="g-btn"
                  disabled={state.state !== "verified"}
                  onClick={() =>
                    run(state.method === "manual" ? "manual" : "submit")
                  }
                >
                  {state.method === "manual"
                    ? "직접 신청 연습"
                    : "사이트맵 제출 연습"}
                </button>
                <button
                  type="button"
                  className="g-btn"
                  onClick={() => run("disconnect")}
                >
                  검색 연결 해제
                </button>
              </>
            )}
          </div>
        </>
      )}
    </section>
  );
}

function PageEditor({
  page,
  request,
}: {
  page: PageInfo;
  request: RequestChange;
}) {
  const [title, titleOf] = useState(page.title);
  const [description, describe] = useState(page.description);
  const [listed, index] = useState(page.listed);
  return (
    <details>
      <summary>
        {page.path || "홈"} · {page.listed ? "검색 포함" : "검색 제외"}
        {page.reviewRequired && " · 확인 필요"}
      </summary>
      <p>{page.canonical}</p>
      {page.reviewRequired && (
        <p>
          이전에 검색에서 제외한 페이지와 같은지 확인하기 어려워요.
          제목과 설명을 확인하고 검색 포함 여부를 정한 뒤 저장해 주세요.
        </p>
      )}
      <label>
        검색 제목
        <input
          maxLength={80}
          value={title}
          onChange={(e) => titleOf(e.target.value)}
        />
      </label>
      <label>
        검색 설명
        <input
          maxLength={200}
          value={description}
          onChange={(e) => describe(e.target.value)}
        />
      </label>
      <label className="conn-check">
        <input
          type="checkbox"
          checked={listed}
          onChange={(e) => index(e.target.checked)}
        />
        검색에 포함
      </label>
      <button
        className="g-btn"
        type="button"
        disabled={!title.trim() || !description.trim()}
        onClick={() =>
          request(
            "/metadata",
            {
              releaseId: page.releaseId,
              path: page.path,
              title,
              description,
              listed,
            },
            "검색 정보를 저장했어요. 변경 후에는 소유 확인과 제출이 필요해요.",
          )
        }
      >
        검색 정보 저장
      </button>
      <pre>{page.head}</pre>
    </details>
  );
}
