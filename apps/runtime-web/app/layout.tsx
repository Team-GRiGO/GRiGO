import "../../../packages/renderer/style.css";
import "./closed.css";
export const metadata = { title: "GRiGO · 교육 사이트" };
export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ko">
      <body>{children}</body>
    </html>
  );
}
