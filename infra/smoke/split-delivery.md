# 분리 DB에서 공개 주소와 복원 확인 (#107, S07)

여기서 `live`와 `sandbox`는 모두 로컬의 일회용 PostgreSQL 시험 DB다.
모의 로그인과 합성 사이트만 사용한다. `https://workshop.example.test/`는
주소 표시 예시다. 실제 DNS, 인증서, CloudFront를 만들지 않는다.

## 실행

- 다른 사용자나 서비스가 없는 로컬 PostgreSQL 17에서 임시 DB와 역할을
  생성할 수 있는 연결을 `GRIGO_POSTGRES_INTEGRATION_URL`에만 지정한다.
  값은 테스트 출력·이슈·커밋에 남기지 않는다.
- 저장소 루트에서 `python -m pytest -q -rs tests/test_split_delivery.py tests/test_postgres_boundaries.py`를 실행한다.
  연결이나 역할 생성 조건이 맞지 않아 건너뛴 항목은 성공으로 집계하지 않는다.
  별도 Docker 복원 시험은 이 명령의 필수 조건이 아니다.
- `tests/split_fixtures.py`가 각각 다른 control, sandbox, live DB와 역할별
  로그인을 준비하고 종료 시 정리한다. SQL을 따로 검토할 때는
  `infra/postgres/prototype/`의 control DB에 `control.sql`, `control-grants.sql`,
  각 대상 DB에 `runtime.sql`, `runtime-grants.sql`, `visibility-grants.sql`,
  `delivery-grants.sql` 순으로 적용한다. 역할은 시험이 먼저 만든다.
- `GRIGO_STORAGE=postgres-test`, `GRIGO_SPLIT_DB_TEST=1`에서
  `GRIGO_RUNTIME_TARGET`과 `GRIGO_DELIVERY_TARGET`을 같은 대상으로 설정한다.
  `GRIGO_TEST_DELIVERY_PUBLIC_{LIVE,SANDBOX}_URL`은 `grigo_delivery_public`
  역할로 전환할 수 있는 대상별 전용 로그인이다. 운영·시험 계정을 섞지 않는다.
  기존 게시 작업자 연결과 공개 중단·재개용 `grigo_visibility_owner` 연결은 분리한다.

## 직접 확인할 값

| 담당 | 동작 | 기대 결과 |
| --- | --- | --- |
| Snoopykid · 제작자 | 공개 주소에 `workshop`, 추가 페이지에 `about`을 넣고 공개 요청을 보낸다. | 접수 응답은 202와 `pending`이다. 작업자 실행 전에는 주소가 새 화면을 보여주지 않는다. |
| Snoopykid · 작업자 | 모의 게시 작업자를 한 번 실행하고 동일 요청을 재시도한다. | 완료 응답은 `live`다. 주소나 페이지 설정만 다시 열어도 같은 공개본이 보이며 이력은 1개다. |
| 방문자 | 런타임 API의 `GET /hosts/workshop`, `GET /hosts/workshop/about`을 조회한다. | 같은 `releaseId`와 메뉴가 보인다. 저장만 한 페이지는 404다. 이름 선택 전에는 `GET /sites/{siteId}/pages`와 `GET /sites/{siteId}/pages/about`으로 확인한다. |
| 다른 제작자 | 같은 주소를 쓰려 하거나 다른 사이트의 접수 결과를 조회한다. | 주소가 이미 사용 중임을 알린다. 다른 사이트의 접수 결과는 403이다. 대상 DB가 주소 충돌을 발견하면 기존 공개본을 유지하고 `DOMAIN_TAKEN`으로 끝낸다. |
| 제작자 | 2세대를 공개한 뒤 이력의 1세대 해시와 확인한 초안 버전으로 복원을 요청한다. | 오래된 해시·세대·초안은 409다. 처리 중 다른 탭의 자동 저장이 선택한 초안을 덮지 않는다. 복원 후 세대는 3이고 확인한 초안의 수정 번호만 한 번 증가한다. |
| Snoopykid · 공개 중단 | 전달 작업자를 멈추고 게시를 요청한 다음 공개 중단을 누른다. 기존 공개본을 다시 연 뒤 작업자를 시작한다. | 대기 요청은 `PUBLISH_CANCELLED`이고 뒤늦게 실행해도 공개본이나 주소를 바꾸지 않는다. 이미 전달돼 확인만 늦을 때는 해당 버전의 이력을 남기고 그 버전을 내린다. |
| 제작자·방문자 | 공개를 중단하고 다른 이름으로 다시 연다. | 중단 중에는 두 조회 경로 모두 503과 `SITE_UNPUBLISHED`만 반환한다. 재개하면 기존 주소와 새 주소가 같은 공개본을 가리킨다. |
| Snoopykid · 운영 점검 | 점검 도중 공개를 중단한 뒤 다시 연다. 새 버전을 게시하고 과거 중지 키를 재전송한다. | 앞선 점검 결과는 폐기되고 기존 장애는 `UNPUBLISHED`로 닫힌다. 재개한 세대는 새로 점검한다. 과거 응답을 다시 받아도 현재 공개본과 점검은 유지된다. |
| Snoopykid · 장애 복원 | 2세대의 장애 복원을 승인한다. 작업자가 시험용 주소 충돌이나 사진 오류를 반환할 때마다 제작자의 결과 조회 전에 운영자 장애 목록을 연다. | 사진 오류가 한두 번 나면 `restoring`을 유지한다. 세 번째 사진 오류나 주소 충돌이 발생하면 `manual`과 `RESTORE_FAILED`가 한 번만 기록되고 2세대 공개본이 유지된다. |
| Snoopykid · B 호환 | 새 시험 DB에서 B의 초기 행 없이 `/sites/founder-b`를 조회하고 승인된 시안을 공개한다. | 조회는 기본 v1을 반환하고 DB를 쓰지 않는다. 첫 승인 후 v2가 되며 중지된 행은 기본본 대신 503을 반환한다. |

## 호환과 한계

예전 단일 페이지 이벤트는 선택 필드를 생략해 기존 해시를 유지한다.
전용 연결이 없으면 이전 방식의 단일 페이지 게시는 유지되며, 추가 페이지·새 주소·
초안 기준 복원은 501, 호스트 조회는 503이다. 새 이벤트를 읽을 수 있는
작업자와 대상 스키마를 먼저 준비한다. 구형 작업자로 돌아가기 전에 새 형식의
미처리 요청과 공개 세대를 확인한다. 주소와 메뉴가 담긴 테이블은 보존한다.

이 시험은 게시 작업자와 HTTP 응답의 일치까지 다룬다. 실제 인터넷 공개,
브라우저 화면, 외부 저장소의 이미지와 운영 DB 복구는 별도 확인 대상이다.
