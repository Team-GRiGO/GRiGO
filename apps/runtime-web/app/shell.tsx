import "../../../packages/renderer/style.css";
import { StagingMark } from "../../../packages/renderer/staging-mark";
import "./closed.css";
import "../../../packages/renderer/apply.css";
import "./login.css";
import "./booking.css";
import "./public-site.css";
// layout과 global-error가 함께 쓰는 문서 틀. metadata는 클라이언트 코드에 둘 수 없어 layout에 남긴다.
export function Shell({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <head>
        {process.env.NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN === "https://grigo.site" && (
          <script
            dangerouslySetInnerHTML={{
              __html: "if(location.origin==='https://api.grigo.site' && location.pathname==='/')location.replace('https://grigo.site/'+location.search+location.hash)",
            }}
          />
        )}
      </head>
      <body>{children}<StagingMark /></body>
    </html>
  );
}
