import { describe, expect, it } from "vitest";
import { attachmentIdentity } from "./attachment-identity";

describe("attachment upload identity", () => {
  it("does not reuse fileIds for different contents with equal metadata", () => {
    const key = attachmentIdentity();
    const a = new File(["A"], "same.txt", { lastModified: 1 });
    const b = new File(["B"], "same.txt", { lastModified: 1 });
    expect([a.name, a.size, a.lastModified]).toEqual([
      b.name,
      b.size,
      b.lastModified,
    ]);
    const cache = new Map([[key("site", a), "first-file-id"]]);
    expect(cache.get(key("site", b))).toBeUndefined();
    expect(cache.get(key("site", a))).toBe("first-file-id");
  });
  it("keeps response-loss retries stable and separates sites", () => {
    const key = attachmentIdentity();
    const file = new File(["A"], "a.txt");
    expect(key("a", file)).toBe(key("a", file));
    expect(key("a", file)).not.toBe(key("b", file));
  });
  it("invalidates only the selected file when its uploaded ID expires", () => {
    const key = attachmentIdentity();
    const a = new File(["A"], "same.txt", { lastModified: 1 });
    const b = new File(["B"], "same.txt", { lastModified: 1 });
    const cache = new Map([
      [key("site", a), "a"],
      [key("site", b), "b"],
    ]);
    cache.delete(key("site", a));
    expect(cache.get(key("site", a))).toBeUndefined();
    expect(cache.get(key("site", b))).toBe("b");
  });
});
