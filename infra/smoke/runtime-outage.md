# F11 · 관리 서비스 중단 중 공개 요청과 시험 주문 확인 (#183, #187)

## 로컬 재현

저장소 루트에서 실행한다. 연결 정보와 실제 계정이 필요 없다. 시험이 매번 임시 SQLite와 임의의 루프백 포트를 만들고 종료할 때 API 프로세스를 정리한다. B06 시험에서만 관리·공개 API를 실행하는 자식 프로세스에 `GRIGO_TRIAL_PAYMENTS=1`을 지정한다. [시험 가맹점과 가상 상품](trial-payments.md)을 쓰며 외부 결제사를 호출하지 않는다.

```sh
uv run --frozen python -m pytest -q -s tests/test_runtime_outage.py tests/test_forms_processes.py tests/test_releases.py
```

| 관찰할 단계 | 기대 결과 |
| --- | --- |
| 제작자가 승인한 페이지를 공개하고 로그인·신청·예약과 시험 가맹점을 열기 | `/hosts/{slug}`와 `/sites/{siteId}`에서 같은 공개 버전과 로그인 가능 여부를 확인한다. |
| 관리 API 프로세스와 그 안의 모의 AI를 종료 | 새 방문, 모의 Google 로그인, 신청, 정원 한 명인 회차 예약이 성공한다. 공개 프로세스의 Python IP 소켓 연결과 전송 시도는 0건이다. |
| 관리 API가 중단된 채 공개 API도 재시작 | 공개 버전과 회원 세션 및 예약 내역이 유지된다. 같은 이벤트 ID와 신청·예약별 같은 키로 다시 요청해도 접수 번호와 예약 번호가 그대로이고 잔여 자리는 0개다. 다른 모의 카카오 회원의 목록은 비어 있다. |
| 관리 API 복구 | 방문·신청·예약 원장이 각각 1건이고 신청·예약 알림 대기 기록도 각각 1건이다. 관리 화면용 API에서 복구한 주문번호와 금액, 공개 버전과 폼 버전이 일치한다. 알림 발송은 시험하지 않는다. |
| B의 승인 요청을 접수한 직후 관리 API 종료 | 기존 공개본이 유지된다. 복구 후 같은 소유자가 기한 안에 동일한 본문과 `Idempotency-Key`로 재요청하면 같은 요청 ID로 한 세대만 추가된다. 본문 변경은 409다. |

### B06 · 승인 응답을 받지 못한 시험 주문

다음 명령으로 방문·신청·예약과 동일한 중단 구간의 주문 결과만 빠르게 확인한다.

```sh
uv run --frozen python -m pytest -q -s tests/test_runtime_outage.py::test_public_work_survives_control_outage_and_runtime_restart
```

1. 관리 API가 꺼진 뒤 키트 2개를 24,000원에 주문한다. 시험 결제사는 승인하고 응답을 유실한다. 주문 상태는 `UNKNOWN`이다.
2. 공개 API를 재시작한다. 같은 키와 같은 내용으로 재전송하면 같은 주문이 나온다. 같은 키로 수량을 바꾸면 409로 거절한다. 원거래 확인 전 다른 키로 다시 구매하면 `409 RECONCILE_FIRST`로 거절한다.
3. 같은 키로 결과 확인과 주문 재전송을 두 번 반복한다. 같은 주문번호에 `PAID`가 표시된다. 다른 방문자가 주문번호로 조회하면 404다.
4. 결과에서 `outbound attempts 0`, `visits/submissions/bookings 1/1/1`, `stock 25 -> 23`과 `orders/receipts/ledger/notices 1/1/1/1`을 확인한다. 마지막 네 수는 시험 주문, 가상 결제사 영수증, 승인 원장, 알림 대기 행의 건수다.

출력의 `control offline`은 관리 프로세스를 종료한 뒤 다시 시작해 상태 확인에 성공하기까지의 경과 시간이다. `runtime restart`는 공개 프로세스를 종료한 뒤 새 프로세스에서 주소 조회에 성공하기까지의 경과 시간이다. 종료와 기동 사이의 모든 요청 성공을 보장하는 가용성 측정값으로 해석하지 않는다.

SQLite 재개는 외부 게시 대상이 없는 로컬 승인 건에만 적용한다. 재시작만으로 게시하지 않는다. 승인 기한은 연장하지 않으며 취소·실패·만료·이전 형식의 요청과 대상 변경, 진행 중인 외부 전환은 재개하지 않는다. 첫 접수 응답은 같은 키에 대해 유지되므로 최종 결과는 `GET /v1/sites/{siteId}/releases/{requestId}`에서 확인한다.

## 분리 DB 시험과 남은 확인

[폐기 가능한 로컬 PostgreSQL 설정](postgres-readiness.md#separation-and-restore-rehearsal)을 준비한 환경에서만 아래 명령을 실행한다. 접속 설정이 빠져 건너뛴 시험은 통과 수에 넣지 않는다.

```sh
uv run --frozen python -m pytest -q -rs tests/test_postgres_boundaries.py -k "worker or release_delivery or split_app or competing_releases or role_permissions"
```

작업자가 대상 DB에 쓰지 못할 동안 기존 B 공개본과 세션을 유지한다. 대상 쓰기 후 관리 DB에 완료 표시를 못 해도 재시도 후 수신 기록은 1건이다. 이 경로는 단일 페이지 전달 실험이다. 주소 조회는 503, 회원 설정 변경·방문 기록·신청·예약은 501을 유지한다.

- **Snoopykid**가 격리 AWS에서 실제 OAuth, 독립 배포와 DB 경계, 두 가용 영역의 상태 검사 및 태스크 재등록, DB 장애 시간과 실패·유실·중복을 별도로 확인한다. CodeBuild 실행 ID와 커밋, 기대값 및 실제값, 복구 결과를 남긴다. 위 두 프로세스는 SQLite 한 파일을 공유하므로 DB 자체 장애와 다중 AZ는 검증되지 않는다.
- **gmhan99-collab**의 #206·#207 실제 상품·주문 계약이 연결되면 **Snoopykid**가 같은 조건에서 실제 주문 경로의 재시도와 재고 차감을 다시 확인한다. 이번 시험은 로컬 주문 대역과 가상 영수증으로 한정한다.
- **JSZeroDev**와 **Snoopykid**가 게시 대기 및 장애 안내 화면을 검토한다. 브라우저에서는 기존 공개 주소에서 로그인하고 신청과 예약을 보낸 뒤 새로고침하여 예약이 한 건만 보이는지 직접 확인한다. 이 로컬 시험은 브라우저, 실제 도메인 및 운영 전환을 포함하지 않는다.
