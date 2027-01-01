import { expect, it } from "vitest";
import type { Block, Spec } from "@grigo/renderer";
import { changesOf } from "./proposal";

const section = (id: string, props: Block["props"]): Block =>
  ({ id, type: "Cards", variant: "photo", text: "", props });
const page = (...blocks: Block[]): Spec => ({ schemaVersion: 2, set: "photo", blocks });

it("사진형 시안에서 직접 제목과 중첩된 제목을 ID별로 비교한다", () => {
  const current = page(
    section("main", { title: "책을 소개합니다" }),
    section("info", { heading: { title: "안내" } }),
  );
  const candidate = page(
    section("main", { title: "이달의 추천 도서" }),
    section("info", { heading: { title: "참여 안내" } }),
  );
  expect(changesOf(current, candidate)).toEqual([
    { name: "섹션 제목", from: "책을 소개합니다", to: "이달의 추천 도서" },
    { name: "섹션 제목", from: "안내", to: "참여 안내" },
  ]);
  expect(changesOf(current, current)).toEqual([]);
});

it("섹션이 추가, 이동, 삭제되면 위치와 제목이 비지 않는다", () => {
  const a = section("a", { title: "소개" });
  const b = section("b", { title: "제품" });
  const c = section("c", { title: "구매 안내" });
  const d = section("d", { title: "배송 안내" });
  const e = section("e", { title: "반품 기준" });
  expect(changesOf(page(a, b, c, d), page(c, a, b, e))).toEqual([
    { name: "섹션 제목 위치", from: "‘제품’ 아래", to: "맨 위" },
    { name: "섹션 제목", from: "없음", to: "반품 기준" },
    { name: "섹션 제목", from: "배송 안내", to: "없음" },
  ]);
});

it("이전 페이지의 제목·버튼 비교를 유지한다", () => {
  const current = { schemaVersion: 1, blocks: [
    { id: "name", type: "heading", text: "소개" }, { id: "apply", type: "button", text: "신청" },
  ] };
  const candidate = { ...current, blocks: [current.blocks[1], { ...current.blocks[0], text: "주말 수업" }] };
  expect(changesOf(current, candidate)).toEqual([
    { name: "제목", from: "소개", to: "주말 수업" },
    { name: "제목 위치", from: "‘신청’ 버튼 위", to: "‘신청’ 버튼 아래" },
  ]);
});
