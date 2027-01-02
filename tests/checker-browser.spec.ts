import { execFileSync, spawn } from "node:child_process";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { text } from "node:stream/consumers";
import { expect, test } from "@playwright/test";

/** Kill only the processes that draw pages in the browser started by this process, like an OOM kill. */
function killRenderers(root: number) {
  const list = process.platform === "win32"
    ? execFileSync("powershell", ["-NoProfile", "-Command",
        'Get-CimInstance Win32_Process | % { "$($_.ProcessId) $($_.ParentProcessId) $($_.CommandLine)" }'])
    : execFileSync("ps", ["-eo", "pid=,ppid=,args="]);
  const all = list.toString().split("\n").flatMap((line) => {
    const found = /^\s*(\d+)\s+(\d+)\s(.*)/.exec(line);
    return found ? [{ pid: +found[1], parent: +found[2], args: found[3] }] : [];
  });
  const family = new Set([root]);
  for (let size = 0; size !== family.size;) {
    size = family.size;
    for (const { pid, parent } of all) if (family.has(parent)) family.add(pid);
  }
  const renderers = all.filter((p) => family.has(p.pid) && p.args.includes("--type=renderer"));
  for (const { pid } of renderers) process.kill(pid, "SIGKILL");
  return renderers.length;
}

for (const crash of [false, true]) {
  test(crash ? "a crashed page is a checker error" : "a working page passes the checker", async () => {
    let killed = 0;
    const server = createServer((request, response) => {
      if (request.url !== "/sites/s") {
        response.setHeader("content-type", "text/html");
        response.end('<p data-block="a">hello</p><script>fetch("/sites/s")</script>');
        return;
      }
      if (crash) killed += killRenderers(checker.pid!);
      response.setHeader("content-type", "application/json");
      response.end('{"releaseId":"r"}');
    });
    await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
    const checker = spawn(process.execPath, ["workers/checks/browser.mjs"]);
    try {
      const ended = new Promise((done) => checker.on("close", done));
      checker.stdin.end(JSON.stringify({
        url: `http://127.0.0.1:${(server.address() as AddressInfo).port}/`,
        siteId: "s", releaseId: "r", blocks: [{ id: "a", text: "hello" }], cta: [],
      }));
      const [output, code] = await Promise.all([text(checker.stdout), ended]);
      if (crash) {
        expect(killed).toBeGreaterThan(0);
        expect(output).toBe("");
        expect(code).not.toBe(0);
      } else {
        expect(JSON.parse(output)).toEqual({ ok: true, reasons: [] });
      }
    } finally {
      checker.kill();
      server.close();
    }
  });
}
