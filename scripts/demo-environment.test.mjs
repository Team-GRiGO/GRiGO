import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { demoEnvironment } from "./demo-environment.mjs";

test("demo overrides inherited publication settings and local origins", () => {
  const inherited = {
    GRIGO_PUBLISH_STACK: "configured-live-stack",
    GRIGO_PUBLISH_ACCOUNT: "configured-account",
    GRIGO_PUBLISH_DIR: "/configured/build",
    GRIGO_PUBLISH_LOCAL: "1",
    GRIGO_PUBLISH_DOMAIN: "configured.example.test",
    NEXT_PUBLIC_STATIC_PUBLISH: "1",
    NEXT_PUBLIC_DOMAIN_PUBLISH: "1",
    GRIGO_CONTROL_ORIGIN: "https://configured.example.test",
    GRIGO_FORMS_API_ORIGIN: "https://configured.example.test",
    GRIGO_STUDIO_ORIGIN: "https://configured.example.test",
    GRIGO_ADMIN_AUTH_MODE: "cognito",
    GRIGO_FOUNDER_AUTH_MODE: "oauth",
    GRIGO_AUTH_MODE: "oauth",
  };
  const child = { ...inherited, ...demoEnvironment() };
  for (const key of ["STACK", "ACCOUNT", "DIR", "DOMAIN"])
    assert.equal(child["GRIGO_PUBLISH_" + key], "");
  for (const key of ["GRIGO_PUBLISH_LOCAL", "NEXT_PUBLIC_STATIC_PUBLISH", "NEXT_PUBLIC_DOMAIN_PUBLISH"])
    assert.equal(child[key], "0");
  assert.equal(child.GRIGO_CONTROL_ORIGIN, "http://127.0.0.1:8000");
  assert.equal(child.GRIGO_FORMS_API_ORIGIN, "http://127.0.0.1:8001");
  assert.equal(child.GRIGO_STUDIO_ORIGIN, "http://127.0.0.1:3000");
  assert.equal(child.GRIGO_ADMIN_AUTH_MODE, "");
  assert.equal(child.GRIGO_ADMIN_ACCOUNTS, "");
  assert.equal(child.GRIGO_FOUNDER_AUTH_MODE, "mock");
  assert.equal(child.GRIGO_AUTH_MODE, "mock");
  assert.equal(inherited.GRIGO_PUBLISH_STACK, "configured-live-stack");
});

test("each demo uses a separate SQLite data directory", () => {
  const a = demoEnvironment(), b = demoEnvironment();
  assert.match(a.GRIGO_DATA, /^\.local-data\/demo-/);
  assert.notEqual(a.GRIGO_DATA, b.GRIGO_DATA);
  assert.equal(a.GRIGO_STORAGE, "sqlite");
  assert.equal(a.GRIGO_AI_MODE, "mock");
});

// Exercise launcher wiring without importing concurrently or spawning any
// server, AWS process, browser, or real model. Only capture child descriptors.
async function commandsFor(role) {
  let captured;
  const source = readFileSync(new URL("./dev.mjs", import.meta.url), "utf8")
    .replace(/^import .*;\r?\n/gm, "");
  const context = vm.createContext({
    process: { argv: ["node", "dev.mjs", role], platform: "linux" },
    existsSync: () => true,
    demoEnvironment,
    concurrently: (commands) => { captured = commands; return { result: Promise.resolve() }; },
  });
  await vm.runInContext("(async () => {" + source + "})()", context);
  return captured;
}

test("all four demo services receive publication guards", async () => {
  const commands = await commandsFor("demo");
  assert.equal(commands.length, 4);
  assert.equal(new Set(commands.map(({ env }) => env.GRIGO_DATA)).size, 1);
  for (const command of commands) {
    assert.equal(command.env.NEXT_PUBLIC_LOCAL_DEMO, "1");
    assert.equal(command.env.NEXT_PUBLIC_OFFLINE, "0");
    assert.equal(command.env.GRIGO_PUBLISH_STACK, "");
    assert.equal(command.env.GRIGO_PUBLISH_ACCOUNT, "");
    assert.equal(command.env.GRIGO_PUBLISH_DIR, "");
    assert.equal(command.env.NEXT_PUBLIC_STATIC_PUBLISH, "0");
    assert.equal(command.env.NEXT_PUBLIC_DOMAIN_PUBLISH, "0");
    assert.equal(command.env.GRIGO_ROLE, "all");
  }
});

test("normal development launcher does not override publish configuration", async () => {
  for (const command of await commandsFor("all")) {
    assert.equal(Object.hasOwn(command.env, "GRIGO_PUBLISH_STACK"), false);
    assert.equal(Object.hasOwn(command.env, "NEXT_PUBLIC_STATIC_PUBLISH"), false);
    assert.equal(command.env.NEXT_PUBLIC_LOCAL_DEMO, "0");
  }
});
