# PostgreSQL 분리 시험의 조회와 쓰기 (#107)

기본 저장소와 실제 배포 설정은 유지한다. 이 절차는 루프백 전용 일회용 PostgreSQL 17에서 합성 사이트를 만든다. `live`는 로컬 공개 영역의 이름이다. 운영 연결 문자열과 실제 계정은 입력하지 않는다.

## 실행 방법

1. 다른 사용자가 없는 시험 서버에만 DB와 임시 역할 생성이 가능한 `GRIGO_POSTGRES_INTEGRATION_URL`을 지정한다. 로그인 값은 출력하지 않는다.
2. 저장소 루트에서 다음 시험을 실행하고 각 시험의 통과·생략 여부를 확인한다. 시험이 끝나면 생성한 DB, 역할, 임시 파일이 정리된다.

```sh
python -m pytest -q -rs tests/test_split_operations.py tests/test_split_images.py tests/test_split_forms.py tests/test_split_booking.py tests/test_split_delivery.py tests/test_postgres_boundaries.py tests/test_postgres_local_integration.py
```

관련 PR의 정적 검사에서는 CI 전용 임시 PostgreSQL 컨테이너에 연결하고 기존 전체 Python 시험을 한 번 실행한다. 분리 시험, PostgreSQL 경계 및 로컬 통합 시험에 누락이나 생략이 있으면 실패한다. 로컬에서 Docker 복원 조건이 없을 때 생략되는 백업 시험은 별도로 기록한다.

## 담당자와 기대 결과

- Snoopykid · [공개와 복원](split-delivery.md)에서 요청 접수 직후 공개 전 상태, 작업자 전달 후 공개, 같은 요청 재시도, 주소 충돌, 중지·재개와 복원 중 다른 탭 보호를 확인한다. 공개 중지는 방문자에게 503을 돌려준다. 재개 기한이 지나면 409가 나오고 다시 공개해야 한다.
- gmhan99-collab · 같은 방문을 두 번 전송하고 버튼을 눌러 방문자 1명, 버튼을 본 사람 1명, 누른 사람 1명인지 확인한다. 수집을 끄면 403, 이전 공개본 이벤트는 409다. 시간별 저장을 실패시키면 방문 원본도 남지 않는다.
- JSZeroDev · 로그인 허용 후 해당 사이트 회원만 표시되는지 확인한다. 예약을 받고 있다면 로그인 중지는 409다. 회원 전용 설정이 꺼지면 승인 대기 중이던 로그인과 기존 회원 조회를 차단한다. [신청](split-forms.md)과 [예약](split-booking.md)의 소유자·방문자 동작도 대조한다.
- Snoopykid · 관리 쪽 원본 사진이 없어도 승인된 사본은 200, 같은 ETag는 304인지 확인한다. 미선택·다른 사이트·체험 영역과 공개 중지 상태에서는 404다. 사본이 손상되면 작업자가 공개본을 바꾸지 않고 재개도 거절한다. 연속으로 사진 검사에 실패하면 첫 두 번은 대기하고 세 번째에 `failed`와 `SITE_IMAGE_UNAVAILABLE`을 표시한다. 원본을 그대로 두고 새 요청으로 다시 공개하면 손상된 사본이 교체되고 이전 실패는 그대로 남는다.

## 저장과 권한

`tests/split_fixtures.py`에서 사용하는 역할은 기능·소유자/방문자·환경별로 다른 계정이다. 시험 코드가 임의의 로컬 DB에만 부여한다. 업무 경로는 설정된 DB·역할·대상과 실제 연결을 대조하고 사이트 단위로 행 접근을 제한한다. 기본 모의 로그인·제어 DB 부트스트랩은 기존 시험용 어댑터다. 이 결과만으로 운영 RLS와 TLS를 승인하지 않는다.

- `GRIGO_SPLIT_DB_TEST=1`과 `GRIGO_STORAGE=postgres-test`를 함께 쓴다. `GRIGO_TEST_CONTROL_URL`, `GRIGO_TEST_SANDBOX_URL`, `GRIGO_TEST_LIVE_URL`은 서로 다른 로컬 DB다. 기능별 연결 형식은 `GRIGO_TEST_<기능>_<OWNER 또는 PUBLIC>_<LIVE 또는 SANDBOX>_URL`이다. 시험이 각 기능에 필요한 연결만 만든다. 연결 누락은 비활성·501, 대상이나 역할 불일치는 503으로 막는다.
- 공개 이미지 시험은 `GRIGO_TEST_IMAGE_DIR`에 게시자와 작업자, 방문자 서버가 볼 수 있는 전용 임시 디렉터리를 사용한다. 원본 업로드 폴더는 공개하지 않는다. 정제된 WebP의 해시와 사이트·대상을 함께 묶고, 게시한 세대의 목록에 있는 파일만 돌려준다. 시험 디렉터리는 정적 서버에 연결하지 않는다.
- 기본 스키마는 `infra/postgres/prototype`에 있다. 고객 설정 스키마와 권한을 먼저 만든 뒤 예약 권한을 설정한다. 로그인 중지 시에는 예약 필요 여부만 조회한다. 배포와 이미지 시험의 실제 적용 순서는 각 시험 모듈의 `GRANTS`를 따른다.

시험 종료 뒤에는 일회용 저장소를 폐기한다. 기존 RDS 이전, 실제 OAuth, 실제 DNS와 S3 전환, 알림 전송은 이 절차에서 실행하지 않는다.
