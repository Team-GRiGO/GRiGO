import "../../../packages/renderer/style.css";
import "./closed.css";
// layout과 global-error가 함께 쓰는 문서 틀. metadata는 클라이언트 코드에 둘 수 없어 layout에 남긴다.
export function Shell({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <body>{children}</body>
    </html>
  );
}
