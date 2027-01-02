// dev:demo에서 함께 띄운 두 화면에만 적용한다. 빌드 설정 한 개로 시연을 켜지 않는다.
export function localDemo() {
  return (
    process.env.NEXT_PUBLIC_LOCAL_DEMO === "1" &&
    process.env.NEXT_PUBLIC_OFFLINE === "0" &&
    process.env.NEXT_PUBLIC_FOUNDER_AUTH_MODE === "mock" &&
    process.env.NEXT_PUBLIC_AUTH_MODE === "mock" &&
    process.env.NEXT_PUBLIC_STATIC_PUBLISH === "0" &&
    process.env.NEXT_PUBLIC_DOMAIN_PUBLISH === "0" &&
    process.env.NEXT_PUBLIC_CONTROL_API === "http://127.0.0.1:8000" &&
    process.env.NEXT_PUBLIC_RUNTIME_API === "http://127.0.0.1:8001" &&
    process.env.NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN === "http://127.0.0.1:3001" &&
    typeof window !== "undefined" &&
    ["http://127.0.0.1:3000", "http://127.0.0.1:3001"].includes(window.location.origin)
  );
}
