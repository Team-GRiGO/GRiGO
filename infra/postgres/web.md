# EC2 앱의 RDS 전환

2027-01-02 · #135 · develop 387c9c6 기준. SQLite 단일 파일의 작업 중복 방지와 OAuth 연결을 보존하면서 서울 PostgreSQL 한 인스턴스로 이전하는 절차다. 병합·일반 배포 후에도 기본 저장소는 SQLite다. 실제 전환은 백업과 복구 리허설 후 별도 승인한다. 실제 앱의 site/kind/id 키와 JSON 문자열을 유지한다. 회원은 기존 OAuth 조회 키와 내부 식별자를 그대로 복사한다. 창업자와 방문자는 Google·카카오 로그인을 유지한다. 운영자 인증은 별도로 관리한다.

이 단계는 한 DB 안에서 두 역할로 접근을 분리한다. #107의 관리·체험·공개 DB 분리와 #183의 독립 게시 작업자 및 장애 격리는 추가 작업이다.

* 전용 grigo_web DB, TLS verify-full, 생성 권한 없는 grigo_web_control 및 grigo_web_runtime 역할을 사용한다. web.sql은 초기 설정 전용이다. 운영 역할에 스키마 소유권을 주지 않는다. 관리와 방문자 데이터의 분리, 방문자 역할의 사이트별 제한은 DB 정책으로, 관리 역할의 사이트 권한은 기존 API에서 검사한다.
* 비공개 설정 디렉터리 `/etc/grigo`는 root 소유 0700, `/etc/grigo/rds.env`는 root 소유 0600으로 유지한다. GRIGO_STORAGE=rds, GRIGO_RDS_HOST, GRIGO_RDS_CONTROL_PASSWORD, GRIGO_RDS_RUNTIME_PASSWORD가 필요하다. 서울 RDS 공개 CA 묶음만 `/etc/pki/grigo/seoul.pem`에 둔다. 저장소와 명령 로그에 비밀값을 남기지 않는다.
* 전환 전 SQLite 설정으로 새 코드를 먼저 배포한다. EC2에서 스냅샷을 확보하고 작업을 마친 후 쓰기 요청을 차단한다. 기존 프로세스가 모두 종료되면 서비스의 Python으로 python -m infra.postgres.migrate_web --apply를 실행한다. 기본 실행은 각 역할의 삽입·전체 대조 후 롤백한다. 역할별로 커밋하므로 실패하면 전환을 멈추고 두 역할 모두 검증할 때까지 RDS 트래픽을 열지 않는다. 재시도는 같은 값만 허용한다.
* 설정 파일을 활성화하고 서비스를 시작한다. 계정·방문자 로그인, 기존 작업 조회, 게시와 공개 경로를 확인한다. 새 쓰기 전에는 이전 환경 파일과 SQLite로 복구할 수 있다. 단, 같은 RDS에서 #135 코드로 복귀하는 경우 아래 계정 대조를 먼저 실행한다. 새 쓰기 후에는 변경분을 역이관하고 검산한 뒤 전환한다. SQLite 자동 폴백을 사용하지 않는다.
* 시험 기록: EC2에서 역할별 TLS 접속, 교차 회원 쓰기 거부, 실데이터 22건 및 로그인 상태의 #135 이관 대조 후 롤백 확인. #146 포함 실데이터 이관은 별도 검증한다. 배포와 운영 전환은 GitHub main 승인 후 진행한다.

### 이관 전에 서비스 계정으로 공개 CA 확인

승인된 전환 창에서 출처와 내용을 확인한 서울 리전 RDS 공개 CA 묶음의 경로만 `RDS_PUBLIC_CA`에 지정한다. root 셸에서 아래를 실행한다. 비밀 설정 파일이나 개인 키를 복사하거나 `/etc/grigo`에 서비스 계정 접근 권한을 부여하지 않는다.

```sh
set -eu
install -d -o root -g root -m 0755 /etc/pki/grigo
install -o root -g root -m 0644 "${RDS_PUBLIC_CA:?set validated public CA bundle path}" /etc/pki/grigo/seoul.pem
runuser -u ssm-user -- test -r /etc/pki/grigo/seoul.pem
runuser -u ssm-user -- test -s /etc/pki/grigo/seoul.pem
```

서비스와 이관 프로그램은 같은 CA 경로와 `verify-full`을 사용한다. 파일 읽기 검사는 인증서 검증을 대신하지 않는다. 양 역할의 실제 호스트 이름과 TLS 연결은 이관 전에 별도로 확인한다.

2026-12-29 · #132 운영자 로그인 호환성 (#135, #146). logins의 studio와 admin은 관리 역할만 접근한다. SQLite 운영자 세션과 실패 기록은 복사하지 않으므로 전환 후 다시 로그인한다. 기존 DB는 초기화 SQL을 재실행하지 않고 전환 전에 기존 두 로그인 정책을 ALTER POLICY로 함께 변경한다. #146 파티션 설치 시 attempt도 포함한다. 복원 시 운영자 접근을 차단한 뒤 기존 복구 절차를 따른다.


## #146 인증 이관과 복구 순서

2026-12-30 · 기존 로그인이 가려지거나 복귀 후 회원 ID가 달라지는 사고를 막는다. 전용 grigo_web에서 스키마 소유자로 실행한다. 앱·워커와 자동 배포를 중단하고 스냅샷을 확보한다. 기존 회원·세션이 들어간 #135 DB에 oauth.sql을 덮어쓰지 않는다. 별도 빈 대상에서 먼저 연습한다.

1. 새 대상에만 다음 순서로 실행한다. web.sql의 역할과 정책은 #135 최신본이어야 한다. oauth.sql은 파일 안에서 트랜잭션을 시작하고 커밋하므로 다른 트랜잭션 안에 넣지 않는다.

   ```sh
   psql -X -v ON_ERROR_STOP=1 -d grigo_web --single-transaction -f infra/postgres/web.sql &&
   psql -X -v ON_ERROR_STOP=1 -d grigo_web -f infra/postgres/oauth.sql &&
   psql -X -v ON_ERROR_STOP=1 -d grigo_web -f infra/postgres/web_features.sql &&
   psql -X -v ON_ERROR_STOP=1 -d grigo_web -f infra/postgres/web_images.sql &&
   psql -X -v ON_ERROR_STOP=1 -d grigo_web -f infra/postgres/web_voice.sql &&
   psql -X -v ON_ERROR_STOP=1 -d grigo_web -f infra/postgres/web_catalog.sql &&
   psql -X -v ON_ERROR_STOP=1 -d grigo_web -f infra/postgres/web_orders.sql &&
   python -m infra.postgres.migrate_web &&
   python -m infra.postgres.migrate_web --apply &&
   python -m infra.postgres.migrate_web &&
   psql -X -v ON_ERROR_STOP=1 -d grigo_web -f infra/postgres/web_sites.sql
   ```

2. 최초와 부분 실패 재시도 모두 같은 원본을 사용한다. 원본에는 제공자가 없으므로 NULL만 허용한다. 이미 제공자가 채워지면 일반 재시도를 차단한다. 담당자가 역할과 오류 종류를 확인해 기존 연결의 출처를 조사한다. 제공자 덮어쓰기나 일괄 NULL 초기화를 하지 않는다. 트래픽 개시 뒤에는 초기 이관을 재실행하지 않는다.
3. #132 운영자는 새로 로그인한다. 기존 운영자 세션과 실패 시도는 이관하지 않는다. 공개 역할에서 운영자 기록을 조회·추가·삭제할 수 없는지 확인한다. #120 방문 수집은 테이블과 권한을 확인하고 수집을 끈 사이트에 기록이 남지 않는지 검사한 뒤 활성화한다.

### 같은 RDS에서 #135로 복귀할 때

새 쓰기 이후 코드 단독 롤백 금지. 양쪽 버전의 쓰기를 멈추고 백업 후 소유자 권한으로 아래 결과가 0인지 확인한다. 신규 계정은 같은 트랜잭션에서 구버전 키도 쓴다. 호환 기록을 제거하지 않는다.

```sql
SELECT count(*) AS mismatched
FROM grigo.oauth_links l FULL JOIN
 (SELECT site,id,data FROM grigo.records WHERE kind='member') m
 ON l.site=m.site AND l.subject_key=m.id
WHERE l.user_id IS NULL OR m.id IS NULL OR to_jsonb(l.user_id) <> m.data::jsonb;
```

누락만 있는 경우 백업 후 아래 역이관을 실행하고 위 건수를 다시 확인한다. 충돌·반대 방향 누락이 있으면 전환 중지. 소유자와의 연결을 확인할 때까지 기존 ID를 덮어쓰지 않는다.

```sql
BEGIN;
LOCK TABLE grigo.records,grigo.oauth_links IN ACCESS EXCLUSIVE MODE;
INSERT INTO grigo.records(site,kind,id,data)
 SELECT site,'member',subject_key,to_jsonb(user_id)::text FROM grigo.oauth_links
 ON CONFLICT DO NOTHING;
COMMIT;
```

동일 계정으로 새 버전 → #135 → 새 버전에서 내부 ID·사이트 소유권을 확인한다. #135에서 생성된 계정도 검증된 로그인 때 기존 키를 재사용한다. SQLite로 복구할 경우 게시·작업·회원·세션의 변경분 전체를 역이관해야 한다.

### 격리 회귀 시험

PostgreSQL 17 임시 클러스터를 로컬 루프백에만 연다. grigo_web_control, grigo_web_runtime LOGIN 역할을 생성하고 관리자와 두 역할에 로컬 시험 암호를 설정한다. GRIGO_OAUTH_PG_PORT와 PGPASSWORD를 그 클러스터에만 지정한다. 다음 명령은 임의 이름의 시험 DB를 만들고 정리한다. 포트 설정이 없으면 PostgreSQL 시험은 건너뛰므로 CI 결과와 구분한다.

```sh
python -m pytest -q tests/test_rds_cutover.py tests/test_rds_oauth.py tests/test_rds_features.py
```

아래 결과를 확인한 뒤에만 전환 리허설로 넘어간다.

1. 수집을 끄면 방문이 거부되고 켜면 같은 이벤트를 두 번 보내도 방문과 클릭은 각 한 번이다. 시간대별 집계와 기존 7열 방문 기록을 함께 읽는다.
2. 접수·예약을 재전송해도 각각 한 건만 저장된다. 예약 취소 뒤 좌석이 복구되고 공개 역할은 이전 신청 답변과 운영자 로그인에 접근할 수 없다.
3. 관리 역할은 종료한 작업의 임대·실행·입력·호출 및 닫힌 장애 정보만 삭제할 수 있다. 작업 결과·초안·열린 장애는 남는다. 호출량 기록의 0.5초 잠금 대기는 공유 잠금을 잡기 전에 설정한다.
4. 원본과 이관본의 내용이 다르면 전환을 중단한다. 방문·시간·신청·회차·예약·알림 테이블이 없던 과거 스냅샷도 읽을 수 있다. 공개 역할이 신청 답변을 읽지 않도록 전체 값은 관리 역할로 재검사한다. 이관 후 `All feature tables matched`를 확인한다.
5. DB 기본 정렬이 `en_US.UTF-8` 등인 환경에서도 `grigo.records.id`와 모든 파티션에 `COLLATE "C"`를 사용한다. `j:`로 시작하는 호출 기록을 정리할 때 `j0:`와 다른 사이트의 호출은 남아야 한다. 신규 및 기존 빈 스키마 경로를 모두 시험한다.
6. 정적 신청 주소 확인은 공개 역할의 읽기 전용 연결로 처리한다. 관리 쓰기 잠금을 보유한 동안에도 마지막으로 커밋한 주소만 허용한다. 동시에 같은 사이트와 호스트를 확인하는 동안만 결과를 공유한다. 이미 끝난 허용 결과는 주소 이전 후 재사용하지 않는다. 프로세스마다 최대 4건, 진입 대기 0.5초, 연결 제한 2초, 풀에서 대여 대기 2.5초, 잠금 대기 250ms, 문장 실행 750ms다. 한도 초과와 DB 오류는 별도 경고로 남기고 출처를 거부한다.
7. 정적 게시의 시작·상태·실패 기록과 CDN 전환 후 공유 쓰기 잠금을 다시 얻을 때 잠금 대기 30초, 문장 실행 35초를 적용한다. 잠금을 얻은 뒤 일반 요청의 6초·12초로 복귀한다. 대기 한도를 넘기거나 전환 결과가 불확실하면 예약을 유지하고 실제 포인터와 공개 세대를 대조한다. 예약을 지우거나 게시를 반복하지 않는다.
8. 공개 페이지·호스트·공개 상태·접수 설정과 복구 예약의 첫 조회는 읽기 전용 스냅샷을 사용한다. 이전 게시 이력 보완, 요청 만료 기록, 장애 목록 정리는 일반 쓰기 풀을 사용한다. CDN 응답을 기다리는 게시 네 건이 있어도 이 경로와 전환 기록용 연결은 남는다. 실제 복구 기록을 바꿀 때에는 게시 연결을 얻은 뒤 예약을 다시 대조한다.
9. 연결 풀은 프로세스와 용도에 따라 분리한다. 각 풀에서 최소 0개, 최대 4개(전환 저널은 2개)를 열고 48건까지 대기한다. 풀 대기 한도나 최초 쓰기 잠금 대기 시간이 초과되면 일반 API는 503과 `Retry-After: 1`을 반환한다. 이미 보낸 쓰기는 먼저 상태를 확인하고 같은 요청 키로 재시도한다. 정적 출처 검증은 오류 시 계속 거부한다. 토큰 기록의 0.5초와 정적 게시의 30초는 각각 풀 대기와 최초 쓰기 잠금 대기를 합한 한도다. CDN 응답 뒤의 잠금 재획득은 별도 30초를 쓴다. 이때 실패하면 단순 재시도를 안내하지 않는다. 전환 예약을 보존하고 공개 주소와 저널을 대조한다.
10. 유휴 연결은 60초 후 축소하고 반납 시 세션을 초기화한다. 관리·공개를 같은 프로세스에서 모두 사용하면 최대 26개다. 관리 전용은 최대 14개, 공개 전용은 최대 12개다. 전환 전 웹 포트와 점검 워커 등 실제 프로세스 수로 연결 상한과 DB 여유를 대조한다. 배포 시 uv.lock으로 의존성을 맞추고 역할 비밀번호 변경 시 프로세스를 재시작한다.

같은 로캘 이름이라도 정렬 제공자에 따라 구두점 순서가 달라진다. 격리 클러스터에서 `SELECT 'j:'::text < 'j;'::text`가 참이면, ICU 지원 PostgreSQL에서 별도 임시 클러스터를 `--locale-provider=icu --icu-locale=en-US`로 초기화해 거짓인 환경에서도 `tests/test_rds_features.py`를 실행한다. 운영 DB의 기본 로캘은 변경하지 않는다.

별도의 `tests/test_rds_admin.py`를 실행하려면 같은 임시 클러스터에 비어 있는 시험 DB를 하나 더 만들고 위의 세 SQL 파일을 순서대로 적용한다. GRIGO_TEST_PG_PORT와 GRIGO_TEST_PG_DB를 그 시험 DB에만 지정한다. 실제 소셜 로그인, TLS 및 실환경 응답 시간은 승인된 별도 환경에서 확인한다.


## 2026-12-30 · #135 설정 유실 차단과 재검산

전환 전 서버는 SQLite를 유지한다. 전환 후에는 파일 유실 시 오래된 SQLite로 새 요청이 갈 수 있어 두 포트 공통 systemd drop-in을 사용한다. 일반 배포로 이 파일을 설치하거나 제거하지 않는다. alpha.env에 GRIGO_STORAGE나 GRIGO_RDS_*를 넣지 않는다. 기존 선택형 설정을 사용 중인 서버는 템플릿 교체 전에 아래 drop-in부터 설치한다.

1. 전환 직전 별도 터미널에서 창업자·방문자 로그인을 확인한다. 쓰기 유입과 자동 배포를 차단한다. 두 웹 포트, 점검 워커와 복구 명령을 모두 종료한다. 점검 서비스는 아래 명령으로 끄고, 셸에서 실행한 `workers.checks.main --loop`도 종료한다. 진행 중인 복구가 있으면 완료와 예약 상태를 먼저 확인한다. `--apply`는 웹·점검·복구 서비스나 별도 실행 프로세스가 감지되거나 프로세스 검사가 실패하면 중단된다. 이관 중에는 EC2 데이터 폴더의 배타 잠금으로 새 점검·복구 실행을 차단한다. 전환이 끝날 때까지 구버전 명령을 다시 실행하지 않는다. 일관된 원본 스냅샷을 보존한다.
2. 이관 전 일반 실행 → --apply → 일반 실행을 순서대로 수행한다. 일반 실행은 빈 대상에서는 쓰기를 롤백하며, 부분 커밋 또는 완료 후에는 이미 보이는 공개본도 원문 전체로 비교한다. 일반 실행만으로 커밋을 입증할 수 없어 양쪽 역할의 저장 건수도 확인한다.
3. 쓰기 차단 상태에서 다음을 실행한다. 전환 전후 승인받은 포트에 대해서만 실행한다.

1번에서 점검 서비스를 끄는 명령이다. 스위치 파일을 옮겨 두어야 배포나 재부팅으로 다시 켜지지 않는다. 점검 서비스를 설치한 적이 없으면 `systemctl`이 유닛이 없다고 알리며 그대로 진행해도 된다.

```sh
if [ -e /etc/grigo/enable-checks ]; then mv /etc/grigo/enable-checks /etc/grigo/enable-checks.disabled; fi
systemctl disable --now grigo-check@8010 grigo-check@8011
systemctl list-units --all 'grigo-check*'  # active나 activating이 없어야 한다
```

3번에서 실행할 명령이다. 점검 서비스용 drop-in도 함께 설치하되 아직 켜지 않는다.

```sh
set -eu
test -s /etc/grigo/rds.env
runuser -u ssm-user -- test -r /etc/pki/grigo/seoul.pem
runuser -u ssm-user -- test -s /etc/pki/grigo/seoul.pem
install -D -m 0644 infra/ec2/rds-required.conf /etc/systemd/system/grigo-web@.service.d/90-rds-required.conf
install -D -m 0644 infra/ec2/rds-required.conf /etc/systemd/system/grigo-check@.service.d/90-rds-required.conf
systemctl daemon-reload
systemctl start "grigo-web@${PORT:?set active port}"
```

환경 파일이 없으면 서비스 관리자에서 시작을 거부한다. 저장소 값이 비어 있거나 rds와 다를 때, 서비스 계정이 CA 묶음을 읽을 수 없거나 파일이 비었을 때는 ExecStartPre에서 중단한다. 이전 릴리스로 포트만 돌려도 이 제한은 남는다. systemctl cat 및 서비스 로그에서 대상 설정과 상태를 확인한다. 쓰기를 열기 전부터 SQLite 설정과 혼용하지 않는다.

### 전환 후 복구 점검과 워커

현재 버전은 `90-rds-required.conf`가 있으면 `alpha.env`만 읽은 명령이 SQLite를 열지 못한다. 웹과 동일한 릴리스에서 아래처럼 시스템 관리자가 두 설정 파일을 순서대로 읽게 한다. `/etc/grigo`와 파일의 권한은 그대로 둔다. 운영에서는 사전 승인된 대상만 사용한다.

```sh
set -eu
root="/opt/grigo/${PORT:?set active port}"
run_grigo_tool() {
    systemd-run --wait --pipe --collect --uid=ssm-user \
        --property="WorkingDirectory=$root" --property=UMask=0077 \
        --property=EnvironmentFile=/etc/grigo/alpha.env \
        --property=EnvironmentFile=-/etc/grigo/enable-checks.disabled \
        --property=EnvironmentFile=/etc/grigo/rds.env \
        /usr/bin/env GRIGO_PUBLIC_ORIGIN=https://grigo.site "PYTHONPATH=$root:$root/apps/control-api:$root/apps/runtime-api" \
        "$root/.venv/bin/python" -m "$@"
}
run_grigo_tool packages.edge_recovery "${SITE_ID:?set approved site}" --check
```

예약 점검은 읽기 전용이다. 오류는 `state=idle`로 간주하지 않는다. 실제 복구는 [예약 대조 및 복구 절차](../publish/README.md)에 따라 게시를 중단한 상태에서만 수행한다. 점검 워커는 장애 상태와 심박을 쓰므로 전환 및 쓰기 승인이 끝난 뒤 같은 셸에서 `run_grigo_tool workers.checks.main`으로 한 번 실행한다. 상시 점검 서비스를 쓰던 서버는 그 결과를 확인한 뒤 아래 명령으로 다시 켠다. `grigo-check@.service.d/90-rds-required.conf`가 없으면 점검 서비스는 SQLite를 열지 않고 실패한다.

```sh
mv /etc/grigo/enable-checks.disabled /etc/grigo/enable-checks
systemctl enable --now "grigo-check@${PORT:?set active port}"
```

수동 확인은 Snoopykid가 격리 EC2의 두 포트와 별도 명령에서 설정 누락 차단, 점검 중 이관 차단, TLS와 실 연결 수를 확인한다. gmhan99-collab은 접수·방문 및 재시도 결과를, JSZeroDev는 계정과 게시 상태 화면의 503 재시도 안내를 확인한다. 로컬 PostgreSQL 시험에는 AWS·실제 OAuth·systemd 기동이 포함되지 않는다.

### 명시적 SQLite 복구

전환 설정을 되돌려도 이미 실행 중인 프로세스에는 RDS 설정이 남는다. Snoopykid가 아래 순서로 쓰기를 멈추고 복구 대상을 확인한다.

1. 외부 유입과 자동 배포를 차단한다. 두 웹 포트와 점검 워커, 복구 명령을 모두 종료한다. 점검 서비스는 전환 전과 같이 `/etc/grigo/enable-checks`를 옮기고 `systemctl disable --now grigo-check@8010 grigo-check@8011`로 꺼서 재기동도 막는다. 셸에서 실행한 `workers.checks.main --loop`와 별도 실행한 명령도 확인한다. 이미 시작한 게시 복구는 완료와 예약 상태를 먼저 대조한다.
2. 웹·점검·복구 프로세스가 다시 뜨지 않고 RDS에 새 쓰기가 없는지 확인한다. 확인할 수 없으면 설정을 변경하지 않는다. 기존 SQLite 무결성과 스냅샷을 확인한다. RDS에 한 번이라도 썼다면 심박과 장애 상태를 포함해 변경분과 최신 로그인·게시·방문 기록을 역이관하고 대조한다. 대조가 불가능하면 RDS를 유지하고 복구를 중단한다.
3. 복구 승인 후 아래 명령으로 웹 포트가 멈춘 것을 재확인한 뒤 설정을 바꾼다. 이 명령만으로 셸에서 실행한 워커나 복구 명령이 종료되지는 않는다.

```sh
set -eu
systemctl stop grigo-web@8010 grigo-web@8011
mv /etc/systemd/system/grigo-web@.service.d/90-rds-required.conf /etc/grigo/rds-required.disabled
rm -f /etc/systemd/system/grigo-check@.service.d/90-rds-required.conf
mv /etc/grigo/rds.env /etc/grigo/rds.env.disabled
systemctl daemon-reload
systemctl start "grigo-web@${PORT:?set active port}"
```

활성 포트에서 `alpha.env`의 원본 데이터 폴더와 실제 저장소, 로그인 및 기존 공개본을 확인한다. 위 명령은 점검 서비스의 RDS drop-in도 제거한다. 쓰기 승인 후 새 프로세스로 점검을 한 번 실행한다. SQLite 쪽 심박만 갱신되고 RDS 쪽에는 새 기록이 없는지 확인한 뒤 `/etc/grigo/enable-checks`를 되돌리고 `systemctl enable --now "grigo-check@$PORT"`로 점검 서비스를 켠 다음 유입을 복구한다. 대상이 다르면 양쪽 쓰기를 멈춘 상태에서 원인을 조사한다.

시험 서버에서만 환경 파일 없음·값 없음·sqlite·정상 rds의 네 경우로 양 포트 기동을 시험한다.

### 전환 직전 필수 시험

운영과 분리된 PostgreSQL 17에서 두 로그인 역할을 준비한다. 운영자 시험 전용 빈 DB에는 `web.sql → oauth.sql → web_features.sql → web_images.sql → web_voice.sql → web_catalog.sql → web_orders.sql`을 순서대로 적용한다. 이 시험은 이관을 실행하므로 web_sites.sql은 적용하지 않는다. GRIGO_TEST_PG_PORT, GRIGO_TEST_PG_DB, GRIGO_OAUTH_PG_PORT, PGPASSWORD는 로컬 시험 환경에서만 지정한다.

```sh
python -m pytest -q -rs tests/test_rds_admin.py tests/test_rds_oauth.py tests/test_rds_cutover.py tests/test_rds_features.py
```

필수 시험이 실패하거나 건너뛰면 전환을 중단한다. #120을 포함한 방문 수집 중단·역할 경계와 양 역할의 TLS 및 요청 시간은 별도로 기록한다.


## 2026-12-30 · #135 이미 초기화한 서울 대상 확인

스키마 소유자로 psql -X -v ON_ERROR_STOP=1 -d grigo_web -f infra/postgres/inspect_web.sql 실행. 읽기 전용으로 최상위 테이블 건수와 역할·정책을 확인한다. 오류가 나거나 건수가 다르면 중단한다. 발표 전에는 조회만 허용한다.

* 확인 당시 grigo_web의 grigo.records와 grigo.logins는 각 0건, 로그인 정책은 studio만 관리하고 나머지를 방문자에게 허용하는 구버전이다. accounts, oauth_links, visits는 없었다. 이 결과는 시험용 DB와 구분한다. 재확인 없이 DB를 삭제하거나 web.sql을 다시 실행하지 않는다.
* 쓰기 중단·백업·소유권 및 양 역할 확인 후 다시 검사한다. 확인 당시와 동일한 빈 기존 스키마라면 web.sql을 건너뛰고 oauth.sql을 적용한다. 이 스크립트가 기존 logins 권한을 회수하고 새 정책과 운영자 실패 파티션을 만든다. 이어 web_features.sql을 한 번 적용한다. 이미 oauth.sql까지 적용한 빈 대상이라면 web_features.sql부터 이어서 적용한다. 이어서 web_images.sql, web_voice.sql, web_catalog.sql, web_orders.sql을 순서대로 각 한 번 적용한다. web_sites.sql은 이관과 마지막 대조가 끝난 뒤에만 적용한다. 초기화와 증분 SQL은 재실행하지 않는다.
* web_features.sql은 #120의 방문·시간대 테이블과 인덱스, 공개 역할의 주소·공개 페이지·수집 및 접수 설정 조회, 신청·예약·알림과 기존 운영자 세션을 추가한다. 정책 변경과 권한 설정은 한 트랜잭션에서 처리한다. 앱 역할에 테이블 생성 권한을 부여하지 않는다.
* web_images.sql은 기존 web_features.sql까지 적용한 대상에도 별도로 적용할 수 있다. 마이그레이션 소유자가 뷰를 만든다. 공개 역할은 현재 공개본에서 실제로 쓰는 업로드 사진의 사이트·자산 ID·해시만 읽는다. 편집 목록·원본 이름·초안 전용 사진은 읽을 수 없다. 게시를 중지하면 해당 사이트의 행은 보이지 않는다. 이관 검사에 실패하면 쓰기 중단을 유지한다. 이전 API로 되돌릴 때는 뷰를 남겨도 된다. 전환 뒤 신규 쓰기가 있으면 별도의 대조와 복구 없이 이전 DB로 돌아가지 않는다.
* Snoopykid는 합성 사이트에서 대표 이미지와 추가 페이지 사진을 공개한 뒤 양쪽 200, 같은 ETag 재조회 304, 선택하지 않은 사진 404를 확인한다. 공개 중지 뒤 모두 404다. JSZeroDev는 방문자 화면과 기존 버전 복원을 대조한다. 담당자는 `tests/test_rds_features.py`에서 쓰기 중에도 게시 사진 목록이 조회되는지 함께 확인한다.
* `inspect_web.sql`은 DB 기본 정렬과 `records` 및 각 파티션의 `id_collation`을 구분해 출력한다. `web_features.sql`은 이전 빈 스키마의 ID 정렬을 정책 변경 전에 보정한다. 적용 후 ID 열 중 하나라도 `"C"`가 아니면 이관을 중지한다. 이미 구버전 기능 마이그레이션까지 적용한 대상은 전체 스크립트를 다시 실행하지 말고 별도 증분 작업을 준비한다.
* 두 경로 모두 이관 전 운영자 기록의 관리 전용 접근, 수집 중지 설정의 공개 역할 조회와 쓰기 차단을 검증한다. 위 검사를 다시 실행해 전환 전후 건수를 비교한다. SQL이 준비되지 않았거나 대상에 예상 밖의 데이터가 있으면 기존 서비스를 유지한다.


## 2027-01-02 · #107 방문자 역할의 사이트별 행 제한

방문자 API의 쿼리에서 사이트 조건이 빠져도 다른 사이트의 신청·예약·주문·후기·방문·회원·로그인 기록이 나가거나 바뀌지 않게 DB에서도 막는다. `web_sites.sql`이 정책을 만들고, `packages/rds.py`가 요청마다 트랜잭션 안에서만 유효한 `grigo.tenant_id`에 사이트 ID를 넣는다.

* 값이 없으면 아래 예외를 뺀 방문자 데이터는 한 건도 보이지 않고 쓰기는 거절된다. 연결을 다시 쓸 때 이전 값은 남지 않는다.
* 예외는 둘이다. 주소·공개 페이지·공개 상품과 접수 설정(`runtime_public`, 공개 사진 뷰)은 원래 공개 정보이며 주소로 사이트를 찾아야 하므로 제한하지 않는다. 만료된 로그인 기록은 어느 사이트의 방문자가 로그인하든 함께 지우도록 조회·삭제만 허용한다. 지우기 전까지 만료된 행의 해시와 회원 ID는 다른 사이트 요청에서도 읽을 수 있지만 로그인에는 쓸 수 없다.
* 관리 역할은 그대로 모든 사이트를 읽는다. 운영자 현황과 AI 작업 복구가 여러 사이트를 다루므로 별도로 설계한다. 이 제한은 #107의 관리·체험·공개 DB 분리를 대신하지 않는다.
* 이관은 여러 사이트를 한 트랜잭션에서 쓰고 대조하므로 정책을 켠 뒤에는 실패한다. 정책을 먼저 켰다면 트래픽을 열지 말고 빈 대상에서 다시 시작한다.
* 쓰기를 열기 전에 `inspect_web.sql`에서 `site_scope` 정책 12개를 확인한다. 적용을 빠뜨리면 사이트를 지정한 방문자 요청은 모두 실패한다. 제한 없이 열리지는 않는다.
* 사이트 값을 넣지 않는 이전 릴리스는 정책이 켜진 DB에서 방문자 기능이 동작하지 않는다. 전환 전에 두 포트 모두 이 변경을 포함한 릴리스인지 확인한다.
* 방문자 역할에 새 테이블을 열 때는 같은 형식의 정책을 함께 만든다. 빠뜨리면 `tests/test_rds_features.py`의 `test_every_visitor_table_is_limited_to_one_site`가 실패한다.
