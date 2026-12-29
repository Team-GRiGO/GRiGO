import "../../../packages/renderer/style.css";
import "./design-system.css";
import "./home.css";
import "./login.css";
import "./studio.css";
import "./compare.css";
// layout과 global-error가 함께 쓰는 문서 틀. metadata는 클라이언트 코드에 둘 수 없어 layout에 남긴다.
export function Shell({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <head>
        <link
          rel="stylesheet"
          href="https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css"
        />
      </head>
      <body>{children}</body>
    </html>
  );
}
