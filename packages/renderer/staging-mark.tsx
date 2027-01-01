// The EC2 build flags are public and fixed at build time. Both products use
// the same mark and link to their own release marker on the gateway.
export function stagingRevision() {
  const sha = process.env.NEXT_PUBLIC_GRIGO_STAGE_SHA;
  if (
    process.env.NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN !== "https://staging.grigo.site" ||
    !sha || !/^[0-9a-f]{40}$/.test(sha)
  ) return null;
  return sha;
}

export function StagingMark() {
  const sha = stagingRevision();
  if (!sha) return null;
  const safeArea = "env(safe-area-inset-bottom, 0px)";
  // Full-screen section frames do not give the body any height. Pin the link
  // to the viewport, but leave scroll room below ordinary pages' last control.
  return (
    <div style={{ height: `calc(44px + ${safeArea})` }}>
      <a
        data-grigo-stage={sha}
        href="/release.txt"
        target="_blank"
        rel="noreferrer"
        title={`시험 환경 · 배포 버전 ${sha} 확인`}
        style={{
          position: "fixed", bottom: safeArea, insetInline: 0, zIndex: 1,
          display: "flex", alignItems: "center", width: "fit-content", maxWidth: "100%",
          minHeight: 44, marginInline: "auto", borderRadius: "var(--g-r-full, 999px)",
          border: 0, padding: 0, background: "transparent",
          color: "var(--g-text-sub, #444)", outlineColor: "var(--g-focus, #1a8fd0)",
          outlineWidth: 2, textDecoration: "underline", textUnderlineOffset: 3, overflowWrap: "anywhere",
        }}
      >
        <span style={{
          display: "flex", alignItems: "center", minHeight: 34, padding: "0 13px",
          borderRadius: "inherit", background: "var(--g-bg, #fff)",
          boxShadow: "0 0 0 1px var(--g-line, rgba(17,18,22,.08))",
          font: "13px/1.5 var(--g-font, system-ui, sans-serif)",
        }}>
          스테이징 · {sha.slice(0, 8)}
        </span>
      </a>
    </div>
  );
}
