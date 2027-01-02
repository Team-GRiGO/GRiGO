// 소유자와 운영자 모두 페이지 경로와 섹션 번호만 확인한다. 원문 주소는 그대로 표시하지 않는다.
export function heldLocation(detail: unknown) {
  if (typeof detail !== "string") return;
  const match = /^STOCK_PHOTO_UNAVAILABLE:([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?):([1-9]\d?(?:,[1-9]\d?){0,19})$/.exec(detail);
  if (!match || match[1].startsWith("xn--")) return;
  return { path: match[1], sections: match[2].split(",").join(", ") };
}

export class PhotoRestoreError extends Error {}
export function photoRestoreIssue(status: number, detail: unknown) {
  if (status === 503 && detail === "STOCK_PHOTO_CHECK_FAILED")
    return new PhotoRestoreError("공용 사진의 승인 상태를 확인할 수 없어 복원하지 않았어요. 사진 승인 정보를 확인해 주세요.");
  if (status !== 409 || typeof detail !== "string" || !/^STOCK_PHOTO_UNAVAILABLE(?::|$)/.test(detail)) return;
  const page = heldLocation(detail);
  const where = page ? "/" + page.path + " 페이지 " + page.sections + "번째 섹션" : "복원 대상";
  return new PhotoRestoreError(where + "에 사용할 수 없는 공용 사진이 있어 복원하지 않았어요. 승인된 사진을 사용하는 버전을 확인해 주세요.");
}
