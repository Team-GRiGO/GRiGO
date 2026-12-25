import { offline, Spec } from "@grigo/renderer";
import demo from "../../../fixtures/demo.json";
export type Report = Pick<
  typeof demo.b,
  "dailyVisitors" | "payments" | "incidents" | "asOf" | "reportId"
>;
export type Proposal = {
  current: Spec;
  candidate: Spec;
  candidateHash: string;
  baseRelease: string;
  proposalId: string;
};
type Job = { status: string; jobId: string; spec?: Spec; revision: number };
const b = demo.b;
function publicOrigin() {
  const value = process.env.NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN ?? "http://127.0.0.1:3001";
  const url = new URL(value);
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (
    (url.protocol !== "https:" && !(local && url.protocol === "http:")) ||
    url.username || url.password || url.pathname !== "/" || url.search || url.hash
  ) throw new Error("Invalid NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN");
  return url.origin;
}
export const publicSite = (site: string, version = "v1") =>
  publicOrigin() + "/?site=founder-" +
  site +
  (offline ? "&preview=" + version : "");
async function call(site: string, path: string, body?: unknown, key?: string) {
  const control = (process.env.NEXT_PUBLIC_CONTROL_API || "http://127.0.0.1:8000").replace(/\/$/, "");
  const useSession = process.env.NEXT_PUBLIC_FOUNDER_AUTH_MODE === "oauth";
  const res = await fetch(
    control + "/v1/sites/founder-" + site + "/" + path,
    {
      method: body ? "POST" : "GET",
      credentials: "include",
      cache: "no-store",
      headers: {
        ...(useSession ? {} : { Authorization: "Bearer dev-" + site }),
        ...(body
          ? {
              "Content-Type": "application/json",
              "Idempotency-Key": key || crypto.randomUUID(),
            }
          : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    },
  );
  if (!res.ok)
    throw Error(
      res.status === 409
        ? "409 · 이미 적용됐거나 기준 버전이 달라졌습니다."
        : res.status + " · 요청을 확인하세요.",
    );
  return res.json();
}
export const start = (prompt: string, key: string): Promise<Job> =>
  offline
    ? Promise.resolve({
        jobId: String(Date.now()),
        status: "running",
        revision: 1,
      })
    : call("a", "generations", { prompt }, key);
export const poll = (id: string): Promise<Job> =>
  offline
    ? Promise.resolve({
        jobId: id,
        status: Date.now() - Number(id) > 1800 ? "succeeded" : "running",
        revision: 1,
        spec: demo.a.spec,
      })
    : call("a", "generations/" + id);
export const report = (): Promise<Report> =>
  offline ? Promise.resolve(b) : call("b", "report");
export const proposal = (id: string): Promise<Proposal> =>
  offline
    ? Promise.resolve({ ...b, candidateHash: "local" })
    : call("b", "reports/" + id + "/proposal");
export async function publish(site: string, body: object, key: string) {
  if (offline)
    return {
      requestId: key,
      status: "live",
      publicUrl:
        publicSite(site, "v2") +
        (site === "a"
          ? "#" +
            encodeURIComponent(JSON.stringify((body as { spec: Spec }).spec))
          : ""),
    };
  let result = await call(site, "releases", body, key);
  const deadline = Date.now() + 35_000;
  while (result.status === "pending" && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 300));
    result = await call(site, "releases/" + result.requestId);
  }
  return result;
}
