# 예약 분리 DB 확인 (#107, BOOK)

로컬 PostgreSQL 17의 일회용 클러스터와 합성 자료만 사용한다. 이 문서의
`live`는 로컬 공개본 시험 DB의 이름이다. 운영 DB나 공유 개발 DB에서는
실행하지 않는다. 기본 저장소와 기존 고객 데이터에 변경은 없다.

## 재현

1. 다른 사용자가 없는 로컬 시험 클러스터에서만 임시 DB·역할을 만들 수 있는
   관리 연결을 `GRIGO_POSTGRES_INTEGRATION_URL`에 지정한다. 모의 로그인을
   사용하고 서비스의 실제 키와 외부 주소는 제거한다.
2. 저장소 루트에서 `python -m pytest -q -rs tests/test_booking.py tests/test_split_booking.py`를 실행한다.
   로컬 연결이 없거나 같은 시험 역할이 존재하면 분리 시험은 건너뛴다.
   건너뛴 항목은 통과로 집계하지 않는다.
3. 시험이 임시 control·sandbox·live DB와 전용 역할을 직접 만들고 종료 시
   정리한다. 시험에 사용한 사용자 이름·연결 문자열·연락처를 공유하지 않는다.

## 구성과 경계

- `GRIGO_STORAGE=postgres-test`, `GRIGO_SPLIT_DB_TEST=1`에서만 적용한다.
  시험 코드가 공통 `GRIGO_TEST_{CONTROL,SANDBOX,LIVE}_URL` 및
  `GRIGO_TEST_BOOKING_{OWNER,PUBLIC}_{SANDBOX,LIVE}_URL`을 임시로 지정한다.
  제작자 API는 `GRIGO_DELIVERY_TARGET`, 방문자 API는 `GRIGO_RUNTIME_TARGET`을 따른다.
  전용 연결 미지정 시 501, 대상 불일치나 권한 오류 시 503이며 SQLite로 넘어가지 않는다.
- DB 소유자가 sandbox와 live에 `runtime.sql`, `customers.sql`,
  `booking-grants.sql` 순으로 적용한다. 적용 전에 `grigo_booking_owner`,
  `grigo_booking_public`, `grigo_customers_owner` 역할을 준비한다.
  예약용 로그인은 역할과 대상별로 분리하며 지정한 DB에만 연결할 수 있다.
  모두 슈퍼유저 및 RLS 우회 권한이 없어야 한다.
- 인증된 사이트·회원은 서버가 정한다. 사이트 단위 트랜잭션 잠금 아래 정원을
  세고 예약과 알림 대기 기록을 같이 저장한다. 방문자 쿼리는 본인 이력과
  같은 사이트의 회차별 총 예약 수만 본다. 고객 로그인 담당 역할은
  `SELECT required FROM grigo_booking.login_required`로 현재 사이트에서 예약이
  열려 있거나 시작 전 확정 예약이 남았는지 확인한다. 예약 원문은 읽지 못한다.

## 사람이 확인할 값

| 담당 | 동작 | 기대 결과 |
| --- | --- | --- |
| Snoopykid · 제작자 | 로그인 허용 후 예약을 켜고 정원 1명인 회차를 만든다. 같은 요청 키로 다시 저장한다. | 회차 ID는 하나다. 내용만 바꿔 같은 키를 쓰면 409다. |
| 회원 두 명 | 같은 회차에 예약하고 내 목록을 본다. 상대 예약 취소를 시도한다. | 한 명만 확정되고 잔여 0석이다. 다른 회원의 이력은 보이지 않고 타인 취소는 404다. |
| 제작자와 예약자 | 예약 접수를 닫은 뒤 기한 내 같은 예약을 두 번 취소하고 접수를 다시 연다. | 취소는 한 번만 반영되고 잔여 1석이다. 취소 전에는 로그인 유지가 필요하다. |
| Snoopykid · 게시 담당 | 새 공개본 적용과 이전 공개본 복원 뒤 예약 이력을 다시 조회한다. | 예약 ID와 기존 정원 집계가 유지되고 복원만으로 새 예약이 생기지 않는다. |

시험 범위에는 HTTP 처리와 역할별 SQL, 게시 작업자, 모의 세션 및 알림 대기열 저장이 포함된다.
실제 OAuth, 알림 발송, 다중 서버 부하, RDS 전환·장애 복구, 실결제는 별도 검증 대상이다.
