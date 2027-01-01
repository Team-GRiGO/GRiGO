// node --test infra/terraform/e2e/viewer.test.mjs (Node 22, no AWS calls)
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { target, viewerState } from "./viewer.ts";

const host = "dexampleonly1.cloudfront.net";
const endpoint = "https://" + host;
const now = Math.floor(Date.now() / 1000);
const week = 7 * 24 * 60 * 60;
const encode = data => Buffer.from(data).toString("base64")
  .replaceAll("+", "-").replaceAll("/", "~").replaceAll("=", "_");
const statement = (resource = endpoint + "/*", expires = now + 300) => ({
  Resource: resource, Condition: { DateLessThan: { "AWS:EpochTime": expires } },
});
const make = (...entries) => ({
  "CloudFront-Policy": encode(JSON.stringify({ Statement: entries })),
  "CloudFront-Signature": encode(Buffer.alloc(256, 239)),
  "CloudFront-Key-Pair-Id": "KTESTVIEWERONLY",
  "CloudFront-Hash-Algorithm": "SHA256",
});
const viewer = make(statement());
const raw = JSON.stringify(viewer);

test("only the exact target receives four host-scoped session values", () => {
  const result = viewerState(endpoint + "/", JSON.stringify(viewer, null, 2), now);
  assert.equal(result.cookies.length, 4);
  for (const cookie of result.cookies) {
    assert.equal(cookie.value, viewer[cookie.name]);
    assert.equal(cookie.domain, host);
    assert.equal(cookie.path, "/");
    assert.equal(cookie.expires, now + 300);
    assert.ok(cookie.httpOnly && cookie.secure && cookie.sameSite === "Lax");
  }
  assert.deepEqual(result.origins, []);
  assert.doesNotThrow(() => viewerState(endpoint, JSON.stringify(make(statement(undefined, now + week))), now));
});

test("no credentials on other origins, no production access", () => {
  for (const origin of ["https://staging.grigo.site", "https://isolated.example:8443"]) {
    assert.equal(viewerState(origin, undefined), undefined);
    assert.throws(() => viewerState(origin, raw));
  }
  for (const origin of [
    "https://GRIGO.site.", "https://api.grigo.site:443", "https://origin.grigo.site",
    "https://www.grigo.site/", "http://" + host, "https://viewer@" + host, endpoint + ".",
    endpoint + ":443", endpoint + "/?x=1", endpoint + "/#home", endpoint + "/path",
    "https://cloudfront.net", "https://extra." + host,
  ]) assert.throws(() => target(origin));
  assert.throws(() => viewerState(endpoint + ".example.org", raw));
});

test("reject wider, repeated, expired, overlong and malformed policies", () => {
  for (const policy of [
    make(), make(statement(), statement()), make(statement("*")), make(statement(endpoint + "/")),
    make(statement(endpoint + "/admin/*")), make(statement("https://dotherhost.cloudfront.net/*")),
    make(statement(undefined, now)), make(statement(undefined, now - 1)),
    make(statement(undefined, now + week + 1)), make(statement(undefined, String(now + 1))),
    make({ ...statement(), extra: "*" }),
  ]) assert.throws(() => viewerState(endpoint, JSON.stringify(policy), now));
});

test("cookie failures never echo input values", () => {
  const bad = [
    undefined, "", "null", "[]", raw.slice(0, -2), raw + "!", raw.replace("{", '{"CloudFront-Hash-Algorithm":"SHA1",'),
    JSON.stringify({ ...viewer, additional: "value" }),
    JSON.stringify({ ...viewer, "CloudFront-Hash-Algorithm": "SHA1" }),
    JSON.stringify({ ...viewer, "CloudFront-Key-Pair-Id": "KTESTVIEWERONLY; Path=/" }),
    JSON.stringify({ ...viewer, "CloudFront-Signature": "invalid" }),
    JSON.stringify({ ...viewer, "CloudFront-Policy": encode("malformed-private-text") }),
  ];
  for (const key of Object.keys(viewer)) {
    bad.push(JSON.stringify({ ...viewer, [key]: undefined }));
    bad.push(JSON.stringify({ ...viewer, [key]: "" }));
  }
  for (const value of bad) {
    assert.throws(() => viewerState(endpoint, value, now), {
      message: "Missing, invalid or expired CloudFront viewer",
    });
  }
});

test("discovery does not expose credentials or change legacy smoke selection", () => {
  const cli = createRequire(import.meta.url).resolve("@playwright/test/cli");
  const config = fileURLToPath(new URL("playwright.config.ts", import.meta.url));
  for (const [origin, count, operator] of [
    [endpoint, 2, false], ["https://staging.grigo.site", 2, false], ["https://isolated.example", 2, true],
  ]) {
    const env = {
      PATH: process.env.PATH, SYSTEMROOT: process.env.SYSTEMROOT, NODE_PATH: process.env.NODE_PATH,
      TEMP: process.env.TEMP, TMP: process.env.TMP, HOME: process.env.HOME,
      GRIGO_E2E_TARGET_ORIGIN: origin, GRIGO_E2E_SHA: "1".repeat(40),
      ...(origin === endpoint ? { GRIGO_E2E_VIEWER: raw } : {}),
      ...(operator ? { GRIGO_E2E_FADMIN: "1", CODEBUILD_BUILD_ID: "example" } : {}),
    };
    const run = spawnSync(process.execPath, [cli, "test", "--config", config, "--list", "--reporter=json"],
      { env, timeout: 30000, encoding: "utf8" });
    for (const secret of [viewer["CloudFront-Policy"], viewer["CloudFront-Signature"], viewer["CloudFront-Key-Pair-Id"]]) {
      assert.equal((run.stdout + run.stderr).includes(secret), false);
    }
    assert.equal(run.status, 0);
    const report = JSON.parse(run.stdout);
    assert.equal(report.suites[0].specs.length, count);
    assert.equal(report.suites[0].specs.some(spec => spec.title.includes("서명이 없거나")), origin === endpoint);
  }
});
