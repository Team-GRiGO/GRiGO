import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { localDemo } from "../../../packages/renderer/local-demo";
import { demoEnvironment } from "../../../scripts/demo-environment.mjs";

beforeEach(() => {
  for (const [name, value] of Object.entries(demoEnvironment())) {
    if (name.startsWith("NEXT_PUBLIC_")) vi.stubEnv(name, value);
  }
  vi.stubEnv("NEXT_PUBLIC_OFFLINE", "0");
  vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:3000" } });
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

it("시연용 Studio와 방문자 화면에서만 열린다", () => {
  expect(localDemo()).toBe(true);
  vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:3001" } });
  expect(localDemo()).toBe(true);
  vi.stubGlobal("window", { location: { origin: "https://site.example.test" } });
  expect(localDemo()).toBe(false);
});

it.each([
  ["NEXT_PUBLIC_LOCAL_DEMO", "0"],
  ["NEXT_PUBLIC_OFFLINE", "1"],
  ["NEXT_PUBLIC_FOUNDER_AUTH_MODE", "oauth"],
  ["NEXT_PUBLIC_AUTH_MODE", "oauth"],
  ["NEXT_PUBLIC_STATIC_PUBLISH", "1"],
  ["NEXT_PUBLIC_DOMAIN_PUBLISH", "1"],
  ["NEXT_PUBLIC_CONTROL_API", "https://control.example.test"],
  ["NEXT_PUBLIC_RUNTIME_API", "https://runtime.example.test"],
  ["NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN", "https://site.example.test"],
])("%s 설정이 시연 환경과 다르면 열리지 않는다", (name, value) => {
  vi.stubEnv(name, value);
  expect(localDemo()).toBe(false);
});
