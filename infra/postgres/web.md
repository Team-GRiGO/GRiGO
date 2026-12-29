# EC2 앱의 RDS 전환

2026-12-29 · main 2cc5bb4 기준. SQLite 단일 파일의 작업 중복 방지와 OAuth 연결을 보존하면서 서울 PostgreSQL 한 인스턴스로 이전한다. 실제 앱의 site/kind/id 키와 JSON 문자열을 유지한다. 회원은 기존 OAuth 조회 키와 내부 식별자를 그대로 복사한다. Cognito 식별자를 추정하지 않는다. studio·runtime 설계의 UUID 모델과 분리 발행 워커는 후속 작업이다.

* 전용 grigo_web DB, TLS verify-full, 생성 권한 없는 grigo_web_control 및 grigo_web_runtime 역할을 사용한다. web.sql은 초기 설정 전용이다. 운영 역할에 스키마 소유권을 주지 않는다. 관리와 방문자 데이터의 분리는 DB 정책으로, 개별 사이트 권한은 기존 API에서 검사한다.
* /etc/grigo/rds.env는 root:root 0600으로 관리한다. GRIGO_STORAGE=rds, GRIGO_RDS_HOST, GRIGO_RDS_CONTROL_PASSWORD, GRIGO_RDS_RUNTIME_PASSWORD가 필요하다. /etc/grigo/seoul.pem은 서울 RDS 인증서 묶음이다. 저장소와 명령 로그에 비밀값을 남기지 않는다.
* 전환 전 SQLite 설정으로 새 코드를 먼저 배포한다. EC2에서 스냅샷을 확보하고 작업을 마친 후 쓰기 요청을 차단한다. 기존 프로세스가 모두 종료되면 서비스의 Python으로 infra/postgres/migrate_web.py --apply를 실행한다. 기본 실행은 각 역할의 삽입·전체 대조 후 롤백한다. 역할별로 커밋하므로 실패하면 전환을 멈추고 두 역할 모두 검증할 때까지 RDS 트래픽을 열지 않는다. 재시도는 같은 값만 허용한다.
* 설정 파일을 활성화하고 서비스를 시작한다. 계정·방문자 로그인, 기존 작업 조회, 게시와 공개 경로를 확인한다. 새 쓰기 전에는 이전 환경 파일과 SQLite로 복구할 수 있다. 새 쓰기 후에는 변경분을 역이관하고 검산한 뒤 전환한다. SQLite 자동 폴백을 사용하지 않는다.
* 시험 기록: EC2에서 역할별 TLS 접속, 교차 회원 쓰기 거부, 실데이터 22건 및 로그인 상태의 이관 대조 후 롤백 확인. 배포와 운영 전환은 GitHub main 승인 후 진행한다.

2026-12-29 · #132 운영자 로그인 호환성 (#135, #146). logins의 studio와 admin은 관리 역할만 접근한다. SQLite 운영자 세션과 실패 기록은 복사하지 않으므로 전환 후 다시 로그인한다. 기존 DB는 초기화 SQL을 재실행하지 않고 전환 전에 기존 두 로그인 정책을 ALTER POLICY로 함께 변경한다. #146 파티션 설치 시 attempt도 포함한다. 복원 시 운영자 접근을 차단한 뒤 기존 복구 절차를 따른다.
