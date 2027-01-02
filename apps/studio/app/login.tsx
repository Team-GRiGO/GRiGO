import dynamic from "next/dynamic";
import { HomeLink } from "./logo";
import { PolicyLinks } from "./policy-links";
import { naverEnabled, type Provider } from "./api";

// 이미지가 들어 있어 무겁다. 첫 화면이 느려지지 않게 로그인 화면에서만 불러온다.
const GrigoIntro = dynamic(() => import("./GrigoIntro"), { ssr: false });

// 버튼마다 해당 제공자의 로그인으로 보낸다.
export function Login({ onLogin, failed }: { failed: boolean; onLogin: (provider: Provider) => void }) {
  return (
    <div className="g-login">
      <div className="g-login-side">
        <header className="g-nav">
          <HomeLink />
        </header>
        <main className="g-login-body">
          <h1>로그인</h1>
          {failed ? (
            <p role="alert">로그인을 완료하지 못했어요. 다시 로그인해 주세요.</p>
          ) : (
            <p>아이디어를 홈페이지로 만들어드려요</p>
          )}
          <div className="g-login-options">
            <button
              className="g-social g-social--google"
              type="button"
              onClick={() => onLogin("google")}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 48 48"
                aria-hidden="true"
              >
                <path
                  fill="#EA4335"
                  d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"
                />
                <path
                  fill="#4285F4"
                  d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"
                />
                <path
                  fill="#FBBC05"
                  d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"
                />
                <path
                  fill="#34A853"
                  d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"
                />
              </svg>
              Google로 로그인
            </button>
            <button
              className="g-social g-social--kakao"
              type="button"
              onClick={() => onLogin("kakao")}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 18 18"
                aria-hidden="true"
              >
                <path
                  fill="#000"
                  d="M9 .6C4.029.6 0 3.713 0 7.552c0 2.388 1.558 4.493 3.932 5.745l-.999 3.648c-.088.322.281.579.564.392l4.377-2.889c.369.036.745.056 1.126.056 4.971 0 9-3.113 9-6.952S13.971.6 9 .6z"
                />
              </svg>
              카카오 로그인
            </button>
            {naverEnabled && (
              <button
                className="g-social g-social--naver"
                type="button"
                onClick={() => onLogin("naver")}
              >
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 16 16"
                  aria-hidden="true"
                >
                  <path fill="#fff" d="M10.85 8.56 4.97 0H0v16h5.15V7.44L11.03 16H16V0h-5.15z" />
                </svg>
                네이버 로그인
              </button>
            )}
          </div>
          <PolicyLinks />
        </main>
      </div>
      <div className="g-login-intro">
        <GrigoIntro />
      </div>
    </div>
  );
}
