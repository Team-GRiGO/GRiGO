# 여러 페이지의 연결과 복원 (#229)

#219의 추가 페이지에 선택 항목 `pageId`와 `kind`를 한 쌍으로 더한다. 홈은 `home`으로 예약한다. 글·목록·상세·기능은 각각 `article`, `list`, `detail`, `feature`다. 기존 블록의 `schemaVersion`은 그대로 둔다. 링크는 각 페이지의 `spec.links`에 버튼 ID, 이름, 이동 대상 ID로 저장한다. 한 페이지 안에서는 섹션 ID를 사용한다. 임의의 URL은 받지 않는다.

## 적용 순서

| 설정 | 적용 위치 | 역할 |
| --- | --- | --- |
| `GRIGO_PAGE_LINKS=1` | 제작자 API | 새 형식의 저장을 허용하고 페이지 목록 응답에 `linksEnabled: true`를 포함한다. |
| `NEXT_PUBLIC_PAGE_LINKS=1` | 로컬 Studio 빌드 | 서버에서 쓰기를 허용한 경우 도메인 등록 없이 페이지를 편집하고 기존 방문자 주소로 공개한다. |
| `NEXT_PUBLIC_DOMAIN_PUBLISH=1` | 별도 도메인 게시 환경의 Studio 빌드 | #219의 주소 선택·확인 기능이다. 켜져 있으면 이 방식이 우선한다. 로컬 시험에서는 비워 둔다. |

1. 두 API와 Studio, 공개 렌더러를 함께 갱신하고 `GRIGO_PAGE_LINKS`를 비워 둔다. 예전 단일 페이지와 #219 다중 페이지의 열기, 저장, 공개를 확인한다. 추가 페이지 조회 응답에 `linksEnabled`가 없으면 편집기는 기존 형식을 쓴다. 새 형식의 저장 시도는 `409 PAGE_LINKS_NOT_ENABLED`로 거절한다.
2. 읽는 경로를 모두 확인한 다음 별도 시험 환경의 제작자 API에서만 `GRIGO_PAGE_LINKS=1`로 켠다. 분리 DB 시험에는 쓰기를 열지 않는다. 발행할 때 섹션형 홈의 공통 설정과 머리말·꼬리말은 한 번만 저장하고 조회할 때 각 페이지에 적용한다. 제작 중인 원본과 과거 버전의 해시는 일괄 변경하지 않는다.
3. #206 연동 전 항목 시험은 로컬 SQLite, 모의 AI와 모의 로그인, 외부 게시가 없는 환경에서만 `GRIGO_TRIAL_PAGE_ITEMS=1`로 진행한다. 시험용 새 데이터 폴더에서 아래 코드를 실행한다. 조회 시 서버가 해당 사이트의 공개 가능 항목과 가격을 검증한다. 실제 상품이나 결제가 발생하지 않는다.

```python
from packages.local import db, put

with db() as conn:
    for code, name, amount in (("item_one", "오전 프로그램", 24000), ("item_two", "오후 프로그램", 30000)):
        put(conn, "founder-a", "trial-page-item", code, {
            "available": True, "public": {"id": code, "name": name, "price": amount},
        })
```

## 화면에서 확인하기

로컬 Studio를 실행하거나 빌드하기 전에 `NEXT_PUBLIC_PAGE_LINKS=1`을 설정한다. 제작자 API는 `GRIGO_PAGE_LINKS=1`로 실행한다. `NEXT_PUBLIC_OFFLINE`, `NEXT_PUBLIC_STATIC_PUBLISH`, `NEXT_PUBLIC_DOMAIN_PUBLISH`, `GRIGO_PUBLISH_STACK`은 비워 둔다. 실제 모의 API에 연결하며 기본 방문자 주소는 `http://127.0.0.1:3001/?site=founder-a`다. 다른 포트에서는 제작자 API의 `GRIGO_PUBLIC_ORIGIN`과 Studio의 `NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN`을 같은 방문자 화면 주소로 맞춘다.

- 제작자가 신청 폼을 추가하고 신청 접수를 켠다. 목록과 상세 페이지를 하나씩 만든다. 페이지 설정에서 홈 → 목록, 목록 → 상세(`item_one`), 상세 → 홈에서 신청하기를 연결한다.
- 구형 추가 페이지의 주소를 처음 바꿀 때는 기존 주소와 내용에 ID를 붙인 저장이 성공한 뒤 바뀐 주소를 보낸다. 첫 저장에 실패하면 새 주소를 보내지 않는다. 먼저 ‘다시 저장’을 눌러 두 단계가 끝났는지 확인한다.
- 공개하기 화면에서 ‘미리 볼 페이지’로 홈과 추가 페이지의 본문을 확인한다. 주소를 직접 입력하는 칸이 없고 ‘사이트 보기’가 `?site=founder-a`를 연다. 목록 경로를 `events`로 바꾸면 버튼은 `?site=founder-a&page=events`를 연다.
- 홈의 테마나 상단 메뉴를 바꾸고 공개한다. 추가 페이지도 새 공통 디자인으로 바뀌어야 한다. 추가 페이지 본문을 수정한 뒤 다시 공개해도 예전 테마가 돌아오지 않아야 한다.
- 목록 주소를 바꾸고 공개한다. 홈 버튼으로 새 주소에 도착해야 한다. 상세 가격은 24,000원이고 신청서가 열린다. 한 번 신청하고 다른 버전을 공개한 뒤 이전 공개본으로 복원한다. 페이지 묶음은 이전 상태로 돌아가고 접수한 신청은 남아야 한다.
- 연결된 페이지·항목을 없애거나 신청을 꺼서 다시 공개한다. API가 422로 거절하고 마지막 정상 공개본을 유지해야 한다. 항목 저장소가 없으면 `ITEM_CATALOG_UNAVAILABLE`이 표시된다. 과거 버전으로 복원할 때도 현재 이용 가능 여부를 확인한다.
- 쓰기를 중지하려면 플래그를 끈다. 이미 새 형식이 저장된 사이트는 이를 읽을 수 있는 버전을 유지한다. 구형 프로그램으로 되돌릴 때는 새 저장 전의 격리 사본을 사용한다. 신청 기록을 덮어쓰지 않는다.

저장·복원 확인은 gmhan99-collab, Studio와 공개 화면 확인은 ozdot, 시험 환경과 최종 판단은 Snoopykid가 맡는다. 실제 상품 저장소, 실결제, 운영 사이트 전환은 별도 확인이 필요하다.
