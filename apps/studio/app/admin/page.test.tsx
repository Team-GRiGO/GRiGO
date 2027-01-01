// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import AdminPage from "./page";

vi.mock("../api", () => ({ control: () => "" }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function mockAdminResponse(status: number) {
  const fetchMock = vi.fn().mockResolvedValue({ ok: false, status });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

it("401이면 운영자 등록과 세션 복구를 안내한다", async () => {
  const fetchMock = mockAdminResponse(401);
  render(<AdminPage />);

  const login = await screen.findByRole("link", {
    name: "운영자 계정으로 로그인",
  });
  expect(login.getAttribute("href")).toBe("/v1/admin/cognito/start");
  expect(
    screen.getByText(
      /Cognito 로그인 화면에서 임시 비밀번호를 변경하고 인증 앱을 등록한 뒤.*6자리 코드/,
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(
      /만료되면 다시 로그인.*접속할 수 없거나 인증 기기를 잃어버렸다면 지정 관리자/,
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(/본인 확인을 마친 뒤에도.*운영자 접근 권한/),
  ).toBeTruthy();
  expect(screen.queryByRole("navigation", { name: "운영 메뉴" })).toBeNull();
  expect(screen.queryByText(/회원 ?가입|계정 만들기/)).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith("/v1/admin/me", expect.any(Object));
});

it.each([
  ["failed", "인증을 완료하지 못했습니다. 다시 로그인해 주세요."],
  ["denied", "이 계정에 운영자 접근 권한이 없습니다."],
])("로그인 결과 %s를 안내하고 주소에서 제거한다", async (result, message) => {
  mockAdminResponse(401);
  window.history.replaceState(null, "", `/admin?login=${result}&keep=1`);
  render(<AdminPage />);

  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(window.location.pathname + window.location.search).toBe(
    "/admin?keep=1",
  );
});

it("403이면 접근 권한 오류를 표시하고 보호된 데이터를 요청하지 않는다", async () => {
  const fetchMock = mockAdminResponse(403);
  render(<AdminPage />);

  expect((await screen.findByRole("alert")).textContent).toBe(
    "이 운영 화면에 접근할 권한이 없습니다.",
  );
  expect(screen.queryByRole("navigation", { name: "운영 메뉴" })).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith("/v1/admin/me", expect.any(Object));
});

it("서비스 오류 후 다시 시도하면 운영자 접근 권한을 다시 확인한다", async () => {
  const fetchMock = mockAdminResponse(401).mockResolvedValueOnce({
    ok: false,
    status: 503,
  });
  render(<AdminPage />);

  fireEvent.click(await screen.findByRole("button", { name: "다시 시도" }));
  expect(
    await screen.findByRole("link", { name: "운영자 계정으로 로그인" }),
  ).toBeTruthy();
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
    "/v1/admin/me",
    "/v1/admin/me",
  ]);
});
