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
  return (
    <a
      data-grigo-stage={sha}
      href="/release.txt"
      target="_blank"
      rel="noreferrer"
      title={`시험 환경 · 배포 버전 ${sha} 확인`}
      style={{
        position: "fixed", bottom: 4, left: "50%", transform: "translateX(-50%)",
        zIndex: 9999, borderRadius: 6, padding: "4px 10px", whiteSpace: "nowrap",
        color: "#fff", background: "#773b00", font: "bold 12px/1.5 system-ui",
        textDecoration: "underline", textUnderlineOffset: 3,
      }}
    >
      스테이징 · {sha.slice(0, 8)}
    </a>
  );
}
