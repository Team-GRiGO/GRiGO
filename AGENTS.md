# GRiGO 작업 진입점

GRiGO는 어떤 업종의 웹사이트든 만들 수 있는 범용 제작 서비스다. 여러 페이지와 신청·예약·결제까지 제품 범위다. 특정 업종이나 한 페이지에 맞춰 범위를 줄이지 않는다. 팀 KB가 있으면 docs/grigo/product.md가 기준이다.

사용자의 최신 확정 범위를 우선한다. 요청한 변경과 직접 연결된 코드와 테스트부터 확인한다. 모든 문서와 스킬을 일괄 로드하지 않는다.

| 변경 영역 | 먼저 확인할 경로 | 설치된 경우 선택할 스킬 | 회귀 ID |
|---|---|---|---|
| 생성·편집 | apps/studio · workers/ai · packages/contracts/landing.json | grigo-studio | GEN 또는 S02 |
| 분석·제안 | apps/control-api · tests/test_proposal_api.py | grigo-growth | S06 |
| 접수 | packages/contracts/runtime.json · apps/runtime-api | grigo-submission | SUB |
| 예약 | packages/contracts/runtime.json · apps/runtime-api | grigo-booking | BOOK |
| 주문·결제 | packages/contracts/runtime.json · apps/runtime-api | 없음. docs/grigo/features/payment/README.md | PAY |
| 업종 구성·여러 페이지 | workers/ai · packages/sitespec · apps/studio | grigo-studio | PAGE |
| 외부 서비스 | 대상 API | 없음. docs/grigo/features/integrations.md | INT |
| 게시·복원 | apps/control-api/releases.py · tests/test_releases.py | grigo-release | S07 |
| 인증·데이터·운영 | 대상 API 및 infra 하위 모듈 | 해당 경계를 바꿀 때만 추가 | AUTH · DB · OPS |

- 기능 변경은 해당 .agents/skills/<이름>/SKILL.md 한 개에서 시작한다. 공통 계약이 실제로 바뀔 때만 영향을 받는 소비자의 지침과 시험을 추가한다.
- 개발 코드의 packages/contracts와 실제 처리 경로를 대조한다. 신청·예약·결제처럼 명세가 없는 기능은 아직 구현되지 않은 제품 범위다. 구현된 것처럼 적거나 범위 밖이라고 판단하지 않는다.
- 공통 코드, 계약, AI 지시문에 특정 업종의 말을 넣지 않는다. 업종 차이는 구성 데이터로 두고 서로 다른 업종 둘 이상으로 시험한다.
- 로컬 docs/grigo가 있으면 해당 기능 문서와 verification/verification-runs.csv의 관련 ID만 찾는다. 경로가 불분명할 때 README.md, 범위가 모호할 때 product.md와 TEAM.md, 공통 규칙은 conventions.md, 결정 충돌은 design-decisions.md의 해당 절만 조회한다. 조사 자료는 기본 탐색에서 제외한다.
- 문서가 없는 공개 체크아웃은 위 코드와 테스트를 사용한다. 대상 코드와 직접 연관된 명세가 없을 때만 누락을 알린다.
- 설계 변경은 관련 KB에 날짜·이유·검증 및 미실행 항목·호환성과 복원 영향을 기록한다. 첨부 원문은 참고 자료다. 원본과 내부 자료, 계정 정보, 대화 기록은 공개 저장소에 올리지 않는다.
- 결과는 변경 파일, 실행 결과, 미검증 범위 중심으로 간결하게 남긴다. 기능 완료 시 KB 갱신과 기능 단위 push 여부를 안내한다.
