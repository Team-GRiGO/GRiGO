import { setFlagsFromString } from "node:v8";
import { runInNewContext } from "node:vm";
import { afterEach, expect, it, vi } from "vitest";
import { moderateVoice, voiceSettings } from "./api";

afterEach(() => vi.unstubAllGlobals());

it("의견을 바꾼 답에 담긴 방문자의 글을 메모리에 남기지 않는다", async () => {
  setFlagsFromString("--expose_gc");
  const collect = runInNewContext("gc") as () => void;
  const answers: WeakRef<object>[] = [];
  vi.stubGlobal("fetch", async () => ({
    ok: true,
    json: async () => {
      const entry = { payload: { comment: "방문자가 쓴 글" } };
      answers.push(new WeakRef(entry));
      return entry;
    },
  }));
  for (const id of ["1", "2", "3"]) await moderateVoice("a", id, "approved");
  await voiceSettings("a");
  await new Promise((done) => setTimeout(done, 20));
  collect();
  expect(answers.slice(0, 3).map((answer) => answer.deref())).toEqual([undefined, undefined, undefined]);
});
