import "../../../packages/renderer/style.css";
export const metadata = { title: "GRiGO · 스튜디오" };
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
