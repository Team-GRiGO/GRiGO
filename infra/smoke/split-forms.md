# #107 · 분리 PostgreSQL 신청 접수 확인

Snoopykid는 로컬 관리·체험·공개 DB의 분리와 복원을 확인한다. 접수 목록은 현재 Studio의 **계정 → 신청 목록 보기**를 사용한다. 실제 고객 자료, 외부 주소와 알림 발송은 사용하지 않는다.

## 안전한 재현

기존 [로컬 PostgreSQL 준비](postgres-readiness.md)와 같이 `GRIGO_POSTGRES_INTEGRATION_URL`을 빈 임시 루프백 서버에만 지정한다. 테스트가 새 DB와 역할을 만들고 종료할 때 정리한다. 이미 같은 이름의 역할이 있으면 테스트를 건너뛴다. 건너뛴 결과는 통과로 간주하지 않는다.

```sh
uv run --frozen python -m pytest -q -rs tests/test_split_forms.py
uv run --frozen python scripts/schema.py --check
```

1. 폼이 있는 공개본을 전달하기 전에는 소유자가 열기를 눌러도 409다. 전달 후 소유자만 열고 닫을 수 있다. 열기 전에는 방문자 응답에 `formVersion`이 없다.
2. 공개 폼에서 같은 키로 신청을 세 번 보내도 같은 접수 번호로 201이 돌아온다. 목록과 알림 대기열에 한 건씩만 생긴다. 다른 답변에 같은 키를 쓰면 409, 동의나 필수값이 없으면 422다. 알림 대기열 저장에 실패하면 신청도 저장되지 않는다.
3. 다른 계정에서 이 사이트의 목록·스위치 접근은 403이다. 같은 사이트라도 체험과 공개 DB에서 접수 번호·목록·제한 횟수를 따로 관리한다. 잘못 연결된 전용 DB는 503이다.
4. 공개본 1에서 견적을 받고 공개본 2에서 참가 신청으로 바꾼다. 이전 탭에서 새 요청으로 제출하면 409다. 이전 공개본을 3세대로 복원하고 다시 제출한다. 목록을 최신순으로 읽으면 제출 당시의 항목명이 **연락처 → 이름 → 연락처** 순서다. 공개본 번호는 각 사이트의 실제 공개 이력과 대조한다.
5. 닫으면 기존 탭의 신규 요청은 403이다. 이미 완료한 신청을 같은 키와 답변으로 다시 보낼 때만 이전 접수 번호를 돌려준다.

## 연결과 복원

- `GRIGO_STORAGE=postgres-test`, `GRIGO_SPLIT_DB_TEST=1`을 사용한다. 공개 API는 `GRIGO_RUNTIME_TARGET`, 소유자 API는 `GRIGO_DELIVERY_TARGET`을 따른다. 관리 요청은 사이트 소유권을 먼저 확인한다.
- 새 체험·공개 DB에 각각 `infra/postgres/prototype/runtime.sql`과 `forms-grants.sql`을 적용하고 해당 환경 행을 넣는다. 시험은 이를 자동으로 준비한다. `grigo_forms_public`과 `grigo_forms_owner`는 스키마 소유권·슈퍼유저·RLS 우회 권한이 없는 별도 그룹 역할이다. 로그인 계정은 대상 DB와 담당 그룹에만 연결한다.
- 역할과 대상별 연결 변수는 `GRIGO_TEST_FORMS_PUBLIC_SANDBOX_URL`, `GRIGO_TEST_FORMS_OWNER_SANDBOX_URL`, `GRIGO_TEST_FORMS_PUBLIC_LIVE_URL`, `GRIGO_TEST_FORMS_OWNER_LIVE_URL`이다. 해당 전용 연결이 없으면 501이다. 일반 연결이나 관리 DB로 신청을 우회 저장하지 않는다. 공개 API가 답변을 읽거나 소유자 API가 제출 원문을 바꾸는 권한은 없다.
- 백업 시험은 잠시 쓰기를 멈춘 합성 공개 DB에 `pg_dump --format=custom`을 실행하고, 같은 임시 서버의 빈 DB에 `pg_restore --single-transaction --exit-on-error`로 복원한다. 복원된 DB에만 시험 역할의 연결 권한을 준비한다. 행·정책·대기열을 대조한 뒤 공개 DB용 URL과 두 전용 URL을 함께 새 DB로 지정한다. 접수 3건과 이력 3건은 같아야 한다. 중복 제출 뒤 3건, 닫기 뒤 신규 요청 403, 다시 열고 새로 제출하면 복원본만 4건이다. 주소와 인증값을 로그에 남기지 않는다.
- 원래 시험 DB로 돌아갈 때도 세 URL을 함께 되돌린다. 빈 DB용 스키마를 기존 DB에 다시 적용하지 않는다. 역할 이전, 운영 중 신규 쓰기 보전, RDS 복구와 실제 발송은 별도 검증 대상이다.
