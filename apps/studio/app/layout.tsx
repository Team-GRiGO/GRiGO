import "../../../packages/renderer/style.css";
import "./design-system.css";
import "./home.css";
import "./login.css";
import "./studio.css";
import "./compare.css";
export const metadata = { title: "GRiGO" };
export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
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
