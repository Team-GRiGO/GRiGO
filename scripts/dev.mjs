import concurrently from "concurrently";
import { existsSync } from "node:fs";
const role = process.argv[2] || "all";
const python =
  process.platform === "win32"
    ? ".venv\\Scripts\\python.exe"
    : ".venv/bin/python";
const server = (name, dir, port) =>
  python +
  " -m uvicorn " +
  name +
  ":app --app-dir apps/" +
  dir +
  " --host 127.0.0.1 --port " +
  port;
const commands = {
  studio: "npm run dev -w @grigo/studio -- --hostname 127.0.0.1 --port 3000",
  web: "npm run dev -w @grigo/runtime-web -- --hostname 127.0.0.1 --port 3001",
  control: server("main", "control-api", 8000) + " --no-access-log",
  runtime: server("runtime", "runtime-api", 8001) + " --no-access-log",
  ai: python + " -X utf8 -m workers.ai.provider",
  infra:
    python + " -m http.server 8080 --bind 127.0.0.1 --directory infra/smoke",
};
const selected = {
  all: ["studio", "web", "control", "runtime"],
  fe: ["studio", "web"],
  be1: ["control"],
  be2: ["control", "runtime"],
  ai: ["ai"],
  infra: ["infra"],
}[role];
if (!selected) throw Error("Unknown role");
if (role !== "fe" && !existsSync(python))
  throw Error("Run uv sync --frozen first");
const { result } = concurrently(
  selected.map((name) => ({
    name,
    command: commands[name],
    env: {
      GRIGO_ROLE: role,
      GRIGO_DEV_STUDIO_PUBLIC: "1",
      NEXT_PUBLIC_OFFLINE: role === "fe" ? "1" : "0",
      NEXT_TELEMETRY_DISABLED: "1",
    },
  })),
  { killOthersOn: ["failure", "success"] },
);
try {
  await result;
} catch {
  process.exitCode = 1;
}
