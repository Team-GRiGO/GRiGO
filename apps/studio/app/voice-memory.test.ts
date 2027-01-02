import { setFlagsFromString } from "node:v8";
import { runInNewContext } from "node:vm";
import { afterEach, expect, it, vi } from "vitest";
import { saveVoice, voiceSettings, type VoiceConfig } from "./api";

afterEach(() => vi.unstubAllGlobals());

it("저장한 답을 메모리에 남기지 않는다", async () => {
  setFlagsFromString("--expose_gc");
  const collect = runInNewContext("gc") as () => void;
  const answers: WeakRef<object>[] = [];
  vi.stubGlobal("fetch", async () => ({
    ok: true,
    json: async () => {
      const entry = { config: {} };
      answers.push(new WeakRef(entry));
      return entry;
    },
  }));
  for (let n = 0; n < 3; n++) await saveVoice("a", {} as VoiceConfig, async () => {});
  await voiceSettings("a");
  await new Promise((done) => setTimeout(done, 20));
  collect();
  expect(answers.slice(0, 3).map((answer) => answer.deref())).toEqual([undefined, undefined, undefined]);
});
