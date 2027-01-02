import { RefObject, useEffect, useId, useState } from "react";
import { actionColors, offline } from "@grigo/renderer";

const NAMES: Record<string, string> = {
  kakao: "카카오",
  google: "Google",
  naver: "네이버",
};
const providers = ["kakao", "google"].concat(
  process.env.NEXT_PUBLIC_ENABLE_NAVER === "1" ? "naver" : [],
);

// 방문자 로그인을 켠 사이트의 맨 위 줄과 로그인 창. 로그인은 사이트마다 따로다.
export function Login({
  api,
  site,
  color = "#17181c",
  real,
  say,
  pop,
  onBook,
  onMine,
  onMember,
  onStart,
  onLogout,
  bar = true,
}: {
  api: string;
  site: string;
  color?: string;
  // 진짜 계정으로 로그인하는 서버인지
  real: boolean;
  say: (message: string) => void;
  // 로그인 창. 예약 창에서도 연다.
  pop: RefObject<HTMLDialogElement | null>;
  // 예약을 받는 동안만 있다.
  onBook?: () => void;
  // 로그인한 방문자에게만 보인다. 예약을 받은 적이 없는 사이트에는 없다.
  onMine?: () => void;
  // 로그인한 방문자임을 확인했을 때
  onMember?: () => void;
  // 로그인하러 떠나기 직전
  onStart: () => void;
  // 로그아웃한 뒤. 본인 정보를 보여주던 화면을 비운다.
  onLogout?: () => void;
  // false면 로그인한 동안에만 맨 위 줄을 보여준다.
  bar?: boolean;
}) {
  const id = useId();
  // 로그인한 제공자. 확인하기 전에는 undefined, 로그아웃 상태면 빈 글자
  const [member, set] = useState<string>();
  const at = (path: string) => `${api}/auth/${path}?site=${site}`;

  useEffect(() => {
    if (offline) return set("");
    fetch(at("me"), { credentials: "include", cache: "no-store" })
      .then((r) => {
        if (!r.ok) throw Error();
        return r.json();
      })
      .then((m) => {
        set(m.provider || "");
        if (m.provider) onMember?.();
      })
      .catch(() => {
        set("");
        say("로그인 상태를 확인하지 못했어요.");
      });
  }, []);

  async function logout() {
    say("");
    try {
      if (!offline) {
        const res = await fetch(at("logout"), {
          method: "POST",
          credentials: "include",
        });
        if (!res.ok) throw Error();
      }
      set("");
      onLogout?.();
    } catch {
      say("로그아웃하지 못했어요.\n잠시 후 다시 눌러 주세요.");
    }
  }

  function login(provider: string) {
    if (!offline) {
      onStart();
      return location.assign(at(provider + "/start"));
    }
    set(provider);
    pop.current?.close();
  }

  return (
    <>
      {(bar || member) && <div className="login-bar">
        {onBook && (
          <button type="button" className="login-book" onClick={onBook}>
            예약하기
          </button>
        )}
        {member && onMine && (
          <button type="button" className="login-mine" onClick={onMine}>
            내 예약
          </button>
        )}
        {member ? (
          <>
            <span>{NAMES[member]} 계정으로 로그인했어요</span>
            <button type="button" onClick={logout}>
              로그아웃
            </button>
          </>
        ) : (
          member === "" && (
            <button type="button" onClick={() => pop.current?.showModal()}>
              로그인
            </button>
          )
        )}
      </div>}
      <dialog
        ref={pop}
        className="apply"
        aria-labelledby={id}
        style={actionColors(color)}
      >
        <header>
          <h2 id={id}>로그인</h2>
          <button
            type="button"
            aria-label="닫기"
            onClick={() => pop.current?.close()}
          >
            ✕
          </button>
        </header>
        {!real && (
          <p className="apply-note">
            연습용 로그인이에요. 실제 계정을 쓰지 않아요.
          </p>
        )}
        <div className="login-choices">
          {providers.map((p) => (
            <button
              key={p}
              type="button"
              className="login-with"
              onClick={() => login(p)}
            >
              {NAMES[p]} 로그인
            </button>
          ))}
        </div>
      </dialog>
    </>
  );
}
