# GRiGO · 12/30 교육 랜딩페이지 MVP

[기능별 구현 범위와 검증 기준](#grigo-features) · [진행 중인 작업](https://github.com/Team-GRiGO/GRiGO/issues)

각자 개발 PC에서 같은 소스와 합성 데이터를 사용한다. 시작할 때 AWS 계정, 소셜 로그인 키, LLM 키, Docker가 필요 없다. 이 저장소의 인증·생성·보고·배포는 로컬 모의 구현이다. 실제 고객 데이터와 비밀 키를 넣거나 서버를 외부에 공개하지 않는다.

## 시작하기

Node.js 22.14 이상 22.x 권장 버전은 .nvmrc에 있다. Python 3.12와 uv를 준비한다. ZIP은 먼저 풀고 package.json이 있는 루트에서 아래 명령을 실행한다. Windows PowerShell 기준이며 macOS와 Linux에서는 npm.cmd를 npm으로 바꾼다.

```powershell
npm.cmd ci
npm.cmd run setup
npm.cmd run dev
```

첫 두 줄은 설치다. setup은 uv sync --frozen을 실행한다. FE 단독 개발은 첫 줄만 설치하면 된다. 통합 실행 대신 아래에서 자신의 명령 하나를 골라도 된다. 종료는 Ctrl+C다. 한 PC에서는 같은 포트를 쓰는 모드를 동시에 실행하지 않는다. Python 파일을 수정한 뒤에는 해당 명령을 재시작한다.

| 담당 | 루트 명령 | 바로 확인할 것 | 첫 구현과 공동 AI 실험 |
|---|---|---|---|
| FE | npm.cmd run dev:fe | [제작·보고](http://127.0.0.1:3000) 및 [공개본](http://127.0.0.1:3001/?site=founder-b) | apps/studio, apps/runtime-web, packages/renderer에서 긴 한국어 제목과 드래그 후 링크 검증 |
| BE1 | npm.cmd run dev:be1 | [관리 API](http://127.0.0.1:8000/docs)의 생성·AI 수정·상태·보고·시안 5개 | apps/control-api/jobs.py와 packages/sitespec에서 고정 응답을 작업 처리기로 연결하고 잘못된 출력·시간 초과 시험 |
| BE2 | npm.cmd run dev:be2 | [게시](http://127.0.0.1:8000/docs)와 [공개·인증](http://127.0.0.1:8001/docs) | apps/control-api/releases.py 및 apps/runtime-api/runtime.py에서 OAuth·저장소 교체, 타 사이트와 부적합 편집 거절 시험 |
| Infra | npm.cmd run dev:infra | [V1](http://127.0.0.1:8080/) 및 [V2](http://127.0.0.1:8080/v2.html) | infra/smoke 정적 파일로 동일 URL 전환·복원 환경 구축, 모델 지연과 비용 측정 준비 |
| AI | npm.cmd run dev:ai | 터미널에 단일 랜딩 JSON 출력 후 정상 종료 | workers/ai/provider.py의 generate(prompt) 교체, 기본·긴·모호한 질문 비교 |

**통합 확인** · npm.cmd run dev 실행 후 127.0.0.1의 3000에서 A 생성을 누른다. 별도 브라우저 프로필에서 창업자 B로 로그인하고 기존 공개본 ‘주말 코딩 클래스’와 대시보드를 확인한다. [분석 화면의 세 가지 질문](docs/public/README.md#교육-랜딩페이지-분석-시연)을 확인하고 개선 시안을 비교한다. V2 적용 후 같은 공개 주소에서 제목 변경을 확인한다. A로 돌아가 AI로 문구를 수정하고 카드 순서와 제목을 직접 편집한 뒤 공개 링크를 연다.

**상태 관리** · 통합·BE 모드는 .local-data/mock.sqlite를 공유한다. B를 V1부터 다시 시험하려면 프로세스를 종료한 뒤 PowerShell에서 `$env:GRIGO_DATA=".local-data/run-$([guid]::NewGuid())"`를 설정하고 재실행한다. 새 시크릿 창에서 시작한다. FE 단독은 URL로 미리보기를 전달하며 로그인 상태는 새로고침 시 사라진다. .env.example은 선택 사항이다. 별도 DB 실험에만 `docker compose up -d db`로 PostgreSQL 17을 5435에 띄운다. 로컬 API는 SQLite를 계속 사용한다.

**AI 모드** · `GRIGO_AI_MODE`로 고른다. PowerShell에서 `$env:GRIGO_AI_MODE="cli"`처럼 설정한 뒤 npm.cmd run dev를 실행한다.

| 값 | 동작 |
|---|---|
| `mock` (기본) | 모델을 부르지 않고 정해진 결과를 돌려준다 |
| `real` | Amazon Bedrock을 부른다. `GRIGO_AI_MODEL`, `GRIGO_AI_REGION`과 기본 bearer 모드의 `AWS_BEARER_TOKEN_BEDROCK` 또는 `GRIGO_AI_AUTH=iam` 자격 증명이 필요하고 비용이 든다 |
| `openai` | OpenAI Responses API를 직접 부른다. `OPENAI_API_KEY`가 필요하고 `GRIGO_AI_MODEL` 기본값은 `gpt-6.1-terra`다. AWS와 별도로 과금된다. |
| `cli` | 내 PC에 설치하고 로그인한 Claude Code(`claude`)를 그 로그인으로 부른다. 구독 사용량을 쓰고 요청 문장이 Anthropic으로 전송된다. **개발자 본인의 로컬 시험 전용이다.** 개인 계정으로 다른 사람의 요청을 처리하지 않도록 배포 서버에는 쓰지 않는다. `GRIGO_FOUNDER_AUTH_MODE=oauth`이면 거절한다. 결과는 Bedrock 모델의 품질을 뜻하지 않는다 |

## 컴포넌트 받기

페이지 섹션의 디자인과 규칙은 비공개 컴포넌트 저장소에 있다. 이 저장소에는 사용할 버전만 `components.lock.json`에 적고, 받은 파일은 커밋하지 않는다. 받을 때마다 모든 파일의 체크섬을 확인한다.

| 곳 | 받는 방법 |
|---|---|
| 배포 서버 | `infra/ec2/deploy.sh`가 비공개 S3에서 받는다. 실패하면 새 배포만 멈추고 기존 서버는 그대로 둔다 |
| 개발 PC | 이 저장소 옆에 컴포넌트 저장소를 받아 두고 아래 첫 명령을 실행한다. AWS 계정은 필요 없다 |

```powershell
.venv\Scripts\python.exe -X utf8 scripts/components.py ../GRiGO-components
```

새 버전으로 바꿀 때는 컴포넌트 저장소의 main에 병합되어 S3에 올라간 뒤 아래 명령을 실행하고, 바뀐 `components.lock.json`을 develop으로 PR을 보낸다.

```powershell
git -C ../GRiGO-components fetch origin
.venv\Scripts\python.exe -X utf8 scripts/components.py ../GRiGO-components --pin origin/main
```

서버가 S3를 읽으려면 AWS 관리자가 `infra/ec2/aws-components.sh <인스턴스 ID>`를 먼저 한 번 실행해야 한다.

받은 컴포넌트로 페이지를 만들려면 `GRIGO_SECTIONS`를 `1`로 둔다. 새 페이지마다 코드가 섹션 구성을 새로 뽑고 AI는 글을 쓴다. 두지 않으면 제목·글·카드·버튼으로 된 기존 화면을 만든다. 배포 서버에서는 켜져 있고, 끄려면 서버 환경 파일에 `GRIGO_SECTIONS=0`을 적고 다시 시작한다. 이미 만든 페이지는 만들 때의 형식 그대로 보인다.

```powershell
$env:GRIGO_SECTIONS="1"; npm.cmd run dev
```

## API와 예제

[관리 OpenAPI](packages/contracts/control.json) · [공개 OpenAPI](packages/contracts/runtime.json) · [A 출력 스키마](packages/contracts/landing.json) · [공통 데이터](fixtures/demo.json) · [요청 본문](fixtures/requests.json)

관리 API의 경로 앞에는 `/v1/sites/{siteId}/`가 붙는다. Swagger의 Authorize에는 founder-a용 dev-a 또는 founder-b용 dev-b를 입력한다. HTTP 헤더 예시는 `Authorization: Bearer dev-a`다. 쓰기마다 Idempotency-Key를 보내며 같은 요청의 재전송에만 키를 재사용한다.

| 요청 | 입력과 확인 |
|---|---|
| POST questions | 페이지를 만들기 전에 물을 것. 본문은 generate 예제와 같다 → 200 questions(최대 5개, 예상 대답은 options). 물을 것이 없거나 모의 모드면 빈 목록, 페이지 요청이 아니면 errorCode가 NOT_PAGE_REQUEST. 모델을 부르며(최대 30초) 실패하면 502, 사이트별 동시 2건이나 하루 한도를 넘으면 429. 하루 한도는 GRIGO_DAILY_JOB_LIMIT과 같은 수로 따로 센다. 실패하면 묻지 않고 generations를 보내면 된다 |
| POST generations → GET generations/{jobId} | A의 generate 예제 → 202 running → succeeded 또는 failed. 실제 AI 모드에서 요청에 빠진 정보가 있으면 succeeded에 questions(최대 3개) 포함. 만들기 전에 물어봐서 asked: true를 보냈으면 넣지 않는다. 실패 입력은 mock:fail. errorCode는 GENERATION_FAILED(모델 오류), INVALID_OUTPUT(형식 오류), GENERATION_TIMEOUT(모델 호출 120초 초과 또는 접수 후 기본 130초 초과. 서버 중단으로 남은 작업도 130초가 지난 뒤 조회하면 해당) |
| POST generations/{jobId}/edits → GET generations/{새 jobId} | A의 완성된 jobId와 edit 예제 → 202 running과 새 jobId → succeeded의 spec과 revision 1. 처리하지 못한 내용이 있으면 reason 포함. spec은 화면의 현재 페이지 전체, selected는 고른 블록 id(선택). 오래된 revision이나 완성되지 않은 작업은 409, 원본에 없는 블록은 422. 실패해도 원본 작업은 그대로이며 errorCode와 mock:fail은 생성과 같다 |
| POST generations/{jobId}/cancel | 실행 중인 생성이나 수정을 멈춘다. 본문과 Idempotency-Key는 없다. 200으로 작업의 최종 상태를 반환하며 취소되면 failed와 CANCELLED, 이미 끝난 작업은 그 결과 그대로다. 다시 보내도 같다. 없는 작업은 404. 취소한 뒤 도착한 결과는 버린다. 이미 시작한 모델 호출은 끊지 않고, 취소와 거의 동시에 시작되는 호출은 막지 못할 수 있어 그 비용은 든다. 다시 만들 때는 새 Idempotency-Key를 쓴다 |
| GET draft | A 사이트의 현재 초안 하나. jobId·spec·version·savedAt과, 지금 공개할 때 보낼 revision을 반환한다. 생성이나 수정이 성공하면 서버가 결과를 초안으로 저장하고, 실패·취소되거나 작업 중에 다른 공개가 끝났으면 기존 초안을 유지한다. 초안이 없으면 404 |
| POST draft | saveDraft 예제 → 200과 새 version. version은 화면이 마지막으로 받은 번호이고 초안이 없으면 0. 같은 내용은 다시 보내도 번호가 오르지 않아 Idempotency-Key가 없다. 다른 탭이 먼저 저장했거나, 오래된 revision, 완성되지 않은 작업, 다른 공개가 끝난 작업이면 409. 없는 작업은 404, 원본에 없는 블록은 422 |
| GET report → GET reports/report-b-01/proposal | B의 고정 집계와 개선 시안. 실제 AI 모드에서 시안을 처음 조회하면 AI가 한 번 만들어 저장하고(최대 25초, 일일 작업 한도에 포함) prepared false와 title·reason·about을 함께 반환한다. 이미 적용한 시안은 모의 모드로 바꿔도 공개본과 일치하는 저장본을 우선한다. 저장된 시안이 없으면 모의 모드, AI 실패, 한도 초과에 사전 제작한 시안(prepared true)을 반환한다. 수치에서 이탈 원인을 단정하지 않는다 |
| GET report (A) | 실제로 모은 방문 기록의 집계(synthetic=false). 공개 중이 아니면 404. 모두 하루의 사람 수이고 날짜는 한국 시간이다. cta와 reach는 지금 공개본의 기록만 세고, 어제 같은 공개본의 기록이 있을 때만 before를 준다. 시안(proposal)은 아직 B에만 있다 |
| GET collect, POST collect | 방문 기록을 모을지. 처음에는 true. collect 예제를 보내면 다시 공개하지 않아도 바로 적용되고 이미 모은 기록은 남는다. 같은 값을 다시 보내도 같아 Idempotency-Key가 없다 |
| POST releases → GET releases/{requestId} | BE2 단독은 publishA 또는 publishB 그대로 사용. 통합 A는 실제 jobId·revision·편집 spec 사용. 공개에 성공하면 revision이 1 오르고 GET generations는 공개한 편집본을 반환한다. 다시 공개할 때는 새 revision을 보내며 이전 revision은 409다. B는 선택 후 적용할 때만 게시. 이력이 없는 구버전 B도 기존 공개본이 fixtures/legacy-b.json의 v2와 일치하면 해당 예시의 신청 코드 안내 시안을 사용한다. V1 내용을 V3로 복원하면 시안을 다시 조회해 새 baseRelease(v3)와 새 Idempotency-Key로 V4를 적용한다. 이전 V1 기준 요청은 새 키로 보내면 409다. 202 pending 후 live 또는 failed까지 조회 |
| GET /sites/{siteId} | 8001 공개 API에서 B의 최신 releaseId와 내용을 확인한다. 복원도 새 번호를 발급한다. A는 첫 게시 전 404. collect가 true일 때만 공개 페이지가 방문 기록을 보낸다 |
| POST /sites/{siteId}/events | 8001에서 event 예제 → 204. 로그인과 Idempotency-Key는 없고 같은 eventId는 한 번만 저장한다. 방문 기록을 끔 403, 공개본 없음 404, 예전 releaseId 409, 없는 blockId나 형식 오류 422, 사이트별 하루 5만 건 초과 429 |
| GET /auth/{provider}/start | 8001에서 kakao 또는 google 선택. 네이버는 후속 기능으로 기본 비활성화. ?deny=true로 거절 시험. 모의 callback 이후 3001로 이동하므로 BE2 단독은 리다이렉트와 쿠키를 확인하고 같은 브라우저에서 /auth/me 조회. POST /auth/logout으로 종료 |

생성과 수정은 합쳐서 한 사이트가 동시에 2건까지 한다. 넘으면 429이며, 앞 작업이 끝나거나 취소되면 다시 보낼 수 있다.

BE2 단독 실행 후 다른 PowerShell에서 아래 예제로 B를 전환할 수 있다.

```powershell
$sample = Get-Content fixtures/requests.json -Raw -Encoding UTF8 | ConvertFrom-Json
$headers = @{Authorization='Bearer dev-b'; 'Idempotency-Key'='demo-b-01'}
$url = 'http://127.0.0.1:8000/v1/sites/founder-b/releases'
$result = Invoke-RestMethod -Method Post -Uri $url -Headers $headers -ContentType 'application/json' -Body ($sample.publishB | ConvertTo-Json)
do {
  Start-Sleep -Milliseconds 300
  $state = Invoke-RestMethod -Uri "$url/$($result.requestId)" -Headers $headers
} while ($state.status -eq 'pending')
$state
Invoke-RestMethod -Uri 'http://127.0.0.1:8001/sites/founder-b'
```

401은 인증 누락, 403은 다른 소유자, 404는 없는 리소스, 409는 키 재사용 충돌 또는 오래된 시안, 422는 입력 오류다. 실제 OAuth, 모델 호출, 외부 저장소 복구, 무중단 배포는 팀이 구현·실측할 항목이다.

A 편집본은 블록 삭제·재정렬·문구 수정을 허용한다. 하나 이상 남기고, 연결 대상을 지우면 해당 버튼도 삭제한다. 블록 추가·종류 변경·버튼 대상 변경은 422로 거절한다.

## Studio 창업자 로그인 시험

npm.cmd run dev:be2 실행 후 같은 브라우저에서 http://127.0.0.1:8000/v1/auth/google/start 또는 /v1/auth/kakao/start로 이동한다. 기본 Mock은 Studio 루트(3000)로 돌아온다. BE2 단독 실행 시 8000의 GET /v1/auth/me에서 프로필을 확인하고 POST /v1/auth/logout으로 종료한다. 두 요청은 쿠키를 포함한다. 취소 시험에는 시작 주소에 ?deny=true를 붙인다.

실제 연동 시험에는 관리 API에서 GRIGO_FOUNDER_AUTH_MODE=oauth, GRIGO_CONTROL_ORIGIN, GRIGO_STUDIO_ORIGIN과 제공자별 CLIENT_ID 및 CLIENT_SECRET을 설정한다. 콜백은 관리 API 원점의 /v1/auth/{provider}/callback이다. Studio 빌드에는 NEXT_PUBLIC_CONTROL_API와 NEXT_PUBLIC_FOUNDER_AUTH_MODE=oauth를 설정한다.

1. 각 시연자가 별도 브라우저 프로필에서 인증한 뒤 GET /v1/auth/me의 내부 userId를 확인한다. 제공자와 제공자 회원 ID로 사용자를 구분한다.
2. 서버 관리자는 사이트별로 확인한 내부 userId를 비공개 환경변수에 지정한다. 단일 값 또는 쉼표로 구분한 여러 값을 허용한다. 예를 들어 A의 구글·카카오 계정은 `GRIGO_FOUNDER_A_USER_ID=googleAId,kakaoAId`, B는 `GRIGO_FOUNDER_B_USER_ID=googleBId,kakaoBId`로 설정한다. 실제 /me 값으로 바꾼 뒤 기존 계정 DB를 유지하고 관리 API를 재시작한다.
3. GET /v1/auth/me의 siteId가 founder-a 또는 founder-b인지 확인한다. 미등록 또는 양쪽에 등록된 ID는 null이다. 관리 API는 세션 누락 시 401, 소유권 불일치 시 403을 반환한다.

Mock 시연에서는 기본적으로 Google은 A, 카카오는 B로 로그인한다. 두 창업자를 동시에 시연할 때는 쿠키가 분리된 브라우저 프로필 두 개(또는 일반 창과 시크릿 창)를 쓴다. 같은 프로필의 새 창은 마지막 로그인 세션을 공유한다.

- 다른 조합은 로그인 시작 주소에서 한 번씩 지정한다. 카카오 A는 `/v1/auth/kakao/start?mock_site=founder-a`, Google B는 `/v1/auth/google/start?mock_site=founder-b`를 사용한다. 실제 OAuth에서는 이 옵션을 거절한다.
- 기존 시험용 GRIGO_MOCK_FOUNDER_SITE는 무시한다. 세션 시험 시 dev-a/dev-b 헤더를 생략하고 쿠키를 포함한다. 모의 개발 토큰은 별도 API 시험용이다.

FE는 로그인 후 메인에서 프로필을 조회하고 사진이 null이면 기본 이미지를 표시한다. 로그아웃 POST 성공 후 로그인 화면으로 이동한다. 쿠키 기반 관리 API 요청에는 credentials: include를 사용한다.

### 운영팀 API

창업자 로그인과 별개인 ID/PW로 로그인한다. 가입 화면은 없고 서버 관리자가 계정을 만든다.

1. `.venv` Python으로 `python -m packages.admin_login <ID> admin`을 실행하고 비밀번호(12자 이상)를 입력한다. 조회만 할 계정은 `admin` 대신 `viewer`를 쓴다.
2. 출력된 한 줄을 관리 API의 `GRIGO_ADMIN_ACCOUNTS`에 넣고 재시작한다. 여러 계정은 쉼표로 잇는다. 비밀번호는 저장되지 않고 해시만 남는다. 이 값도 Git에 올리지 않는다.

비밀번호나 역할을 바꾸거나 계정을 지우고 재시작하면 기존 로그인도 끊긴다. 로그인은 8시간 유지된다. 같은 ID로 5번, 같은 접속 주소에서 20번 실패하면 15분 동안 429로 거절한다. ID를 아는 사람이 일부러 잠글 수 있으므로 `admin`처럼 짐작하기 쉬운 ID는 피한다.

| 요청 | 역할 | 내용 |
| --- | --- | --- |
| `POST /v1/admin/login` | 누구나 | `{id, password}`. 성공하면 쿠키와 `{userId, role}`, 틀리면 401, 잠기면 429 |
| `POST /v1/admin/logout` | 누구나 | 로그아웃 |
| `GET /v1/admin/me` | 둘 다 | `{userId, role}` |
| `GET /v1/admin/overview` | 둘 다 | 내 역할, 전체 차단 상태, 사이트별 공개 상태·버전·차단 상태·작업 결과별 누적 건수 |
| `GET /v1/admin/tasks` | 둘 다 | AI 작업과 공개 작업 목록, 최신순. `siteId`, `kind`(`job`, `release`), `outcome`, `limit`(기본 50, 최대 200) |
| `POST /v1/admin/controls` | 관리자 | `{target: "ai" 또는 "publish", blocked, siteId, reason}`. `siteId`를 빼면 전체 사이트. `Idempotency-Key` 필요 |
| `GET /v1/admin/controls` | 둘 다 | 차단·재개 이력, 최신순 |

로그인하지 않으면 401, 권한이 없으면 403이다. 전체와 사이트 중 하나라도 차단이면 창업자의 새 생성·AI 수정 또는 새 공개(복원 포함)를 503으로 거절한다. 이미 접수된 작업은 모델 호출 전이나 공개 전환 전에 `CANCELLED`, `PUBLISH_CANCELLED`로 끝나며 재개해도 다시 실행하지 않는다. 직접 편집, 공개 중인 페이지, 공개 내리기·다시 열기는 그대로 동작한다.

페이지 내용, 요청 문장, 회원 정보는 응답에 없다. 토큰과 비용은 아직 저장하지 않아 제공하지 않는다.

### 창업자 네이버 로그인 (기본 꺼짐)

Control API에 `GRIGO_ENABLE_NAVER=1`, Studio에 `NEXT_PUBLIC_ENABLE_NAVER=1`을 설정하고 재시작한다. Mock은 `/v1/auth/naver/start`로 A, `?mock_site=founder-b`로 B를 시험한다. 제공자 설정은 실행 프로세스에 적용되므로 수강생 로그인을 켜지 않으려면 Runtime과 공유하는 루트 환경에 플래그를 넣지 않는다.

실제 연동은 관리 API의 `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`과 네이버 앱의 콜백 `https://<관리 API 호스트>/v1/auth/naver/callback`이 필요하다. 로그인 후 /me의 내부 userId를 해당 사이트 허용 목록에 추가한다.

## 공개 화면 주소

관리 API와 공개 API의 환경에 `GRIGO_PUBLIC_ORIGIN=https://class.example.com`을 설정한다. Studio 실행 또는 빌드 환경에는 같은 주소를 `NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN`으로 전달한다. 루트 .env는 Python에서 읽는다. Studio는 셸이나 앱별 빌드 환경을 사용한다.

기본값은 http://127.0.0.1:3001이다. 주소는 경로 없는 HTTPS 원점으로 지정한다. 개발용 HTTP는 localhost, 127.0.0.1, [::1]만 허용한다. 실제 OAuth는 HTTPS가 필요하다. 게시 완료 조회 시 현재 설정으로 A/B 링크를 구성한다. 관리 API 주소 설정은 별도다.

## 이전 공개본 복원 · 로컬 관리 API

위 예제로 B의 V2 게시가 완료된 뒤 같은 PowerShell 창에서 실행한다. GET releases는 소유자에게 성공한 세대를 최신순으로 반환한다. 첫 항목은 마지막 성공본이며 현재 노출 여부는 GET publication으로 확인한다. 아래 예제는 V2 상태에서만 V1 내용을 V3로 복원한다.

```powershell
$versions = @(Invoke-RestMethod -Uri $url -Headers $headers | ForEach-Object { $_ })
if ($versions[0].generation -ne 2 -or $versions[1].generation -ne 1) { throw 'Expected V2 and V1' }
$restore = @{
  expectedGeneration = $versions[0].generation
  targetGeneration = $versions[1].generation
  targetHash = $versions[1].specHash
} | ConvertTo-Json
$headers['Idempotency-Key'] = [guid]::NewGuid().ToString()
$receipt = Invoke-RestMethod -Method Post -Uri $url -Headers $headers -ContentType 'application/json' -Body $restore
do {
  Start-Sleep -Milliseconds 300
  $state = Invoke-RestMethod -Uri "$url/$($receipt.requestId)" -Headers $headers
} while ($state.status -eq 'pending')
$state
Invoke-RestMethod -Uri 'http://127.0.0.1:8001/sites/founder-b'
```

재전송 시에는 같은 키와 본문을 유지한다. 세대 또는 해시가 다르면 409를 반환한다. 복원은 사이트 콘텐츠에만 적용하며 수강생 세션은 유지한다. A도 같은 API로 이전 게시를 복원할 수 있다. 복원 후에는 새 기준으로 생성한 초안을 사용한다.

## 합치기 전 점검

- API 모델이나 예제를 바꾸면 `npm.cmd run contracts`로 명세와 요청 예제를 재생성한다. 소비자와 함께 변경하고 PR에서 한 명의 승인을 받는다.
- `npm.cmd run check:contracts`, `npm.cmd test`, `npm.cmd run typecheck`, `npm.cmd run build` 순서로 확인한다.
- 브라우저 시험은 개발 서버를 종료하고 빌드한 뒤 실행한다. 설치된 Edge는 PowerShell에서 `$env:BROWSER_CHANNEL='msedge'`를 설정한다. 기본 Chromium을 쓸 경우 `npx.cmd playwright install chromium`을 한 번 실행한다. 이후 `npm.cmd run e2e`가 독립 DB로 4개 서버를 실행한다.

OpenAI 서버 배포에서는 `GRIGO_OPENAI_SECRET_ARN`을 지정하면 같은 리전의 Secrets Manager JSON에서 `OPENAI_API_KEY`를 읽는다. EC2 역할에는 해당 비밀의 `secretsmanager:GetSecretValue`만 허용한다. 값은 프로세스에 캐시되므로 교체 후 재시작한다. 조회 실패 시 환경변수로 대체하지 않는다. 비밀 ARN 없이 로컬 `OPENAI_API_KEY`를 사용할 수 있다.

### A 사이트 공개 내리기와 다시 열기

소유자 인증 후 `/v1/sites/{siteId}` 아래에서 다음 경로를 사용한다. 두 POST는 본문 없이 `Idempotency-Key` 헤더를 보낸다. 같은 동작의 재전송에만 같은 키를 쓰고 새 동작에는 새 키를 쓴다.

| 요청 | 동작 |
|---|---|
| GET /publication | 현재 상태 조회. 최초 게시 전은 `never`, 공개 중은 `live`, 내렸으면 `unpublished` |
| POST /unpublish | 진행 중 게시를 `failed` / `PUBLISH_CANCELLED`로 종료하고 마지막 공개본을 숨긴다. 첫 게시 취소 시 `never` 유지 |
| POST /reopen | 내린 시각부터 7일 미만에 마지막 성공본을 그대로 노출한다. 기한 만료·공개본 없음은 409 |

응답 예시 `{"status":"unpublished","reopenUntil":"2027-01-04T00:00:00Z"}`. 나머지 상태에서는 기한이 null이다. 재전송은 이전 응답을 돌려주므로 화면을 복구할 때는 GET으로 다시 조회한다. B의 공개 상태 변경은 403이다.

Runtime의 GET /sites/{siteId}는 내린 동안 503과 `{"errorCode":"SITE_UNPUBLISHED"}`만 반환한다. 이 조합에서만 점검 화면을 표시한다. 최초 공개 전은 404다. 기한이 지나도 계속 숨기며 초안과 이력을 보관한다. 최신 revision과 새 키로 POST /releases가 성공하면 다시 공개된다. 내리기와 다시 열기는 revision과 세대를 바꾸지 않는다.

<!-- grigo-feature-matrix -->
<a id="grigo-features"></a>

## 기능별 구현 범위와 검증 기준

각 행의 번호로 작업과 UI 선택 기록을 엽니다. 기존 요청과 겹치는 부분은 해당 이슈에서 이어갑니다. [브라우저 검사 전환](https://github.com/Team-GRiGO/GRiGO/issues/160)과 [현재 E2E 경로](.github/workflows/ci.yml)를 함께 확인합니다.


웹사이트의 제작, 공개, 운영과 개선을 연결한다. 아래 목록은 작업 범위와 검증 목표다. 구현 상태는 develop의 해당 커밋과 실행 결과로 확인한다.

### 변경을 확인하는 순서

1. 새 페이지와 각 모듈에 사이트·버전·요소 ID를 유지한다. 소유권 확인과 파일 권한을 먼저 검증한다.
2. 창업자가 변경 내용을 확인하고 공개한다. 관리 영역이 중단된 동안에도 공개 영역에서 로그인과 접수를 처리한다.
3. 신청 경로에 바로 들어온 사람도 집계한다. 고객의 클릭과 서버의 접수 성공을 구분한다. 창업자가 변경을 승인한 뒤 같은 주소에서 효과를 비교한다.
4. E2E 실행기와 서비스 대상은 모두 AWS에 둔다. GitHub Actions가 CodeBuild의 실행과 결과를 연결한다. 최초 전환 때 브라우저의 실행 위치, 격리 서비스와 커밋을 기록한다. AI 작업은 gpt-6.1-terra로 통일하며 실제 호출 지원과 비용 상한을 먼저 확인한다.

### 소유권과 기능 경계

창업자 대시보드·마이페이지에서 거래와 연동을 보여주는 화면과 외부 처리 API를 연결한다. 계정과 사이트가 바뀌면 권한을 다시 검사한다. 실제 업무 데이터가 없는 경우 사용 가능한 집계 수준만 안내한다.

[관리 계약](packages/contracts/control.json) · [공개 계약](packages/contracts/runtime.json) · [랜딩 구조](packages/contracts/landing.json) · [현재 CI](.github/workflows/ci.yml)


창업자가 고객에게 제공하는 결제는 PG 시험 승인·취소까지, GRiGO 마켓은 무상 크레딧까지 검증한다. LIVE와 CASH는 후속이다. 화면이 생기면 기능 책임자가 PC와 모바일의 표시 방식, 빈 상태, 오류 안내를 선택해 이슈에 근거를 남긴다.

| ID | 기능 | 완료 판단 | 이슈 |
|---|---|---|---|
| 01 | 사이트별 데이터 격리와 동적 기능 모듈 | 필수 기능이 누락되면 게시를 막는다. 모듈과 페이지가 같은 버전으로 공개되고, 준비 요청을 3회 보내도 한 환경만 생긴다. 다른 사이트를 중지해도 정상 동작하고 최종 이전 불일치가 0건이다. 복원 연습 후 구형 경로를 정리한다. | [#124](https://github.com/Team-GRiGO/GRiGO/issues/124) |
| 02 | 공개 버전 전환과 월 단위 사이트 주소 | 중복 요청은 한 건, 필수 자산 검증 실패 시 마지막 정상본을 제공한다. 호스트별 캐시와 중복 주소를 검증하고 등록 응답 유실 시 재조회한다. 월 이용 주소는 등록기관의 도메인 구매와 별도 처리한다. | [#108](https://github.com/Team-GRiGO/GRiGO/issues/108) |
| 03 | 방문 경로를 근거로 개선안을 승인하고 효과 측정 | 3회 방문, 2회 노출, 1회 클릭이면 도달률 2/3, 노출 후 클릭률 1/2이다. 중복·미리보기는 제외한다. 접수 미연동은 클릭까지만 표시한다. 소표본·계측 누락·정책 근거 부족은 보류하고 기준 버전이 바뀌면 재승인한다. 개선 전후 요일과 기기·유입을 맞추고 지표 정의가 달라지면 비교를 보류한다. 동의한 방문 데이터만 익명화해 집계한다. | [#175](https://github.com/Team-GRiGO/GRiGO/issues/175) |
| 04 | 업종별 페이지 구성과 AI 생성 결과의 품질 검증 | 기존 페이지를 다시 열 수 있다. 빈칸·넘침·겹침·허위 정보를 검사하고 한 번 재생성 후 실패하면 차단한다. 같은 요청의 익명 비교에서 새 결과 선택률 70% 이상과 이전 방식 복원을 확인한다. | [#176](https://github.com/Team-GRiGO/GRiGO/issues/176) |
| 05 | 팀 운영자 인증과 트래픽·토큰·비용 대시보드 | 미인증·조회 전용의 변경을 차단한다. 재시도와 누락을 구별하고 원천 합계를 대조한다. 5분 지표와 매일 09시 KST 비용의 지연·정정·복구를 확인한다. 주 DB 장애 중에도 운영자 접근을 검증한다. 적격 로그인 후 첫 생성 접수는 168시간 경계를 포함한다. 미확인 비용과 실제 0원을 분리하고 수정된 원천 값으로 교체한다. | [#177](https://github.com/Team-GRiGO/GRiGO/issues/177) |
| 06 | 첫 제작부터 공개까지 이어지는 사용 안내 | 닫은 환영 카드를 반복 표시하지 않는다. 새로고침 후 이어지고 실제 공개 성공 후에만 완료된다. PC·모바일에서 자동 검사와 사용자 확인을 기록한다. | [#178](https://github.com/Team-GRiGO/GRiGO/issues/178) |
| 07 | 마켓 탐색·복제·좋아요와 무상 크레딧 구매 | 세 종류 각 1개 이상, 기존 초안과 받은 버전 보존, 복사 시 AI 호출 0회, 좋아요 동시 10회에 1건. 한 건 잔액으로 동시 구매 시 한 번만 차감하고 반복 환불 시 한 번만 복구한다. 복제만으로는 서버 생성·과금 0건이다. | [#179](https://github.com/Team-GRiGO/GRiGO/issues/179) |
| 08 | AI 작업 원가와 체험·소진·재사용 정책 | 직접 편집·조회·기존안 승인은 무료다. 마지막 잔액 경합과 성공 후 재전송에 한 번만 차감하고 저장 전 실패·취소는 전액 복구한다. 0에서도 공개와 보고가 유지되고 시험용 무상 지급 후 재사용할 수 있다. 사용량·유지비·기능 구성을 개별로 보여주고 사용자가 고른 과금 단위와 이유를 기록한다. | [#180](https://github.com/Team-GRiGO/GRiGO/issues/180) |
| 09 | 공개 장애를 감지하고 승인한 정상본으로 복원 | 태스크 장애 30초·DB 전환 180초 목표를 격리 AWS에서 측정한다. 새 게시·내림·해시 변경 시 오래된 승인을 거부한다. 다른 사이트와 초안을 보존하고 종료 후 90일 경계와 중복 이벤트를 검증한다. 장애 대응 AI 호출은 0회다. 복원은 승인 직전 5분 내 MFA를 확인한다. 첫 60초간 사이트별 문서·API 각 60회 중 실패는 각각 5건 이하가 목표다. 장애 대응 과정에서 자동 AI 호출은 0회다. | [#181](https://github.com/Team-GRiGO/GRiGO/issues/181) |
| 10 | 업종별 정책 브리핑과 근거 기반 사이트 수정 제안 | 자격 미확정은 질문으로 남기고 만료·철회 시 갱신한다. 외부 검색 지연에도 화면이 열린다. 자세히 보기·관심 없음·나중에 보기·시안 만들기를 제공하고 가격·환불·약관은 승인 후 반영한다. 프로필·근거를 바꿨을 때 만료된 추천이 다시 표시되지 않는다. | [#182](https://github.com/Team-GRiGO/GRiGO/issues/182) |
| 11 | 관리 서비스 장애 중에도 공개 사이트와 업무 유지 | 관리 API와 AI를 차단한 상태에서 새 방문·로그인·기존 내역 조회에 관리 호출 0건. 중단한 게시를 한 번만 반영한다. 관리·태스크·DB 장애별 중단 시간과 실패·유실·중복을 측정한다. | [#183](https://github.com/Team-GRiGO/GRiGO/issues/183) |
| QR | 사이트 QR 코드 발급과 이력 | AWS에서 Chromium으로 QR을 읽어 해당 사이트 주소와 대조한다. 생성 시각·사이트·주소·성공 여부를 기록하고 공개 전 초안을 노출하지 않는다. | [#184](https://github.com/Team-GRiGO/GRiGO/issues/184) |
| PAGE | 여러 페이지와 공통 메뉴 편집 | 저장·재진입·게시 후 순서와 메뉴가 같다. 삭제된 페이지의 참조를 검사하고 충돌 시 기존 초안을 보존한다. 세 업종과 미등록 업종 하나를 확인한다. | [#185](https://github.com/Team-GRiGO/GRiGO/issues/185) |
| FORM | 방문자 문의·신청 접수와 제출 결과 | 격리 AWS에 비식별 입력을 10회 재전송해 한 건 저장한다. 모듈을 끄면 열린 탭의 접수도 거절한다. 공개 버전 복원 후에도 기존 접수를 조회한다. | [#116](https://github.com/Team-GRiGO/GRiGO/issues/116) |
| BOOK | 회원 기반 예약·정원·취소 | 다른 사이트로 세션이 넘어가지 않는다. 마지막 한 자리에 50명이 요청해 한 명만 확정되고 반복 취소해도 한 자리만 복구된다. | [#186](https://github.com/Team-GRiGO/GRiGO/issues/186) |
| PG | 테스트 PG로 주문 승인과 취소 연결 | 실제 청구 없이 시험 승인과 취소가 PG 조회와 일치한다. 게시 중 재전송·중복 통지·응답 유실에도 각각 한 건이고 운영 매출에서 제외된다. | [#187](https://github.com/Team-GRiGO/GRiGO/issues/187) |
| LIVE | 운영 가맹점과 실결제·취소·환불 | 시험 키로 운영 전환을 차단한다. 환불 합계가 승인액을 넘지 않고 중복 통지와 결제사 변경 후에도 원거래 내역이 일치한다. 실제 거래는 별도 승인 후 검증한다. | [#188](https://github.com/Team-GRiGO/GRiGO/issues/188) |
| DASH | 창업자 계정과 여러 사이트 관리 | 본인 소유 사이트만 조회되고 공개 상태가 새로고침 후에도 서버와 일치한다. 계정 변경 시 이전 사이트 정보가 남지 않는다. 탈퇴는 #32에서 추적한다. | [#68](https://github.com/Team-GRiGO/GRiGO/issues/68) |
| ORDER | 신청·예약·주문 관리와 상태 변경 | 권한이 없는 사이트의 기록은 접근할 수 없다. 중복 취소와 실패 후 새로고침에서도 서버 상태·재고·원장과 화면이 일치한다. | [#189](https://github.com/Team-GRiGO/GRiGO/issues/189) |
| CHAT | 방문자 상담 챗봇과 문의 이력 | 다른 방문자와 매장 이력의 접근을 막고 재접속 후 본인 문의만 이어진다. 수집 동의와 보관 기준을 기록한다. | [#190](https://github.com/Team-GRiGO/GRiGO/issues/190) |
| VOICE | 설문·리뷰 작성부터 창업자 조회와 운영자 정제까지 | 같은 제출 ID의 원본과 정제 결과를 대조한다. 권한별 표시와 중복 방지, 개선안 근거 반영을 확인하고 민감한 원문을 운영 로그에서 제외한다. | [#191](https://github.com/Team-GRiGO/GRiGO/issues/191) |
| INT | 알림·지도·검색 등록 연결 | 연결 해제와 제공자 장애 시 다른 사이트가 정상 동작한다. 미인증 발송을 차단하고 지도 실패 시 주소를 표시한다. 제출 상태와 실제 검색 노출을 구분한다. | [#192](https://github.com/Team-GRiGO/GRiGO/issues/192) |
| CREATOR | 외부 제작자 제출과 심사·신고·이의 제기 | 자기 작품 승인 차단, 변경본 재심사, 신고 이력과 배포 중단 후 신규 다운로드 차단을 확인한다. | [#193](https://github.com/Team-GRiGO/GRiGO/issues/193) |
| CASH | 유상 충전·현금 환불·제작자 정산 | 역순·중복 알림에도 충전은 한 번이고 지급·취소 기록과 원천의 차이는 0원이다. 실거래 승인은 따로 기록한다. | [#194](https://github.com/Team-GRiGO/GRiGO/issues/194) |
| PRIV | 방문 기록·상담·첨부의 보관과 삭제 정책 | 보관 만료와 복원 후 삭제 대상의 재노출이 없고 본인과 관리자의 권한 범위를 확인한다. | [#195](https://github.com/Team-GRiGO/GRiGO/issues/195) |
| BACK | 마켓 호환 모듈과 사이트 기능 연결 | 미지원 모듈이 있으면 수신 전 표시하고 활성화를 거절한다. 수신만으로 환경 생성과 크레딧 차감이 발생하지 않는다. | [#196](https://github.com/Team-GRiGO/GRiGO/issues/196) |
| SITE | 사이트 생성과 수정에서 업종 고정 문구 제거 | 서로 다른 업종 3개와 미등록 업종 1개에 같은 계약을 적용한다. 자료가 없으면 해당 블록은 숨기거나 확인 질문으로 전환한다. | [#197](https://github.com/Team-GRiGO/GRiGO/issues/197) |
| FILE | 사이트별 첨부·템플릿 이미지 영속 저장 | 서버 교체 후 과거 공개 이미지가 열리고 다른 매장의 비공개 파일 조회는 0건이다. 미승인 파일을 모델에 전달하지 않는다. | [#128](https://github.com/Team-GRiGO/GRiGO/issues/128) |
| AB | 공개 버전별 무작위 실험과 결과 판정 | 목표와 분모, 기간과 최소 효과를 먼저 등록한다. 표본 비율 이상·표본 부족·목표 변경은 판정 보류로 표시한다. 승인 후 유지·복원·추가 관찰 중 하나를 기록한다. | [#198](https://github.com/Team-GRiGO/GRiGO/issues/198) |
| SITEOPS | 창업자용 연결 상태·데이터·사이트 운영 화면 | 테스트와 운영이 구분되고 다른 사이트로 전환했을 때 이전 매장의 연결 상태가 남지 않는다. 재시도는 같은 요청 키로 처리한다. | [#199](https://github.com/Team-GRiGO/GRiGO/issues/199) |
| AUTH | 창업자 소유권과 로그인 계정 연결 | 기존 사이트의 주소와 소유권을 유지한다. 신규 계정 두 개가 재기동 없이 독립 사이트를 만들고 다른 사이트 조회에 403을 받는다. | [#77](https://github.com/Team-GRiGO/GRiGO/issues/77) |
| EXIT | 회원탈퇴와 계정 데이터 보관 정책 | 중복 요청이 한 건이며 세션과 소유권 재접근을 차단한다. 보관·삭제 정책과 회복 가능 여부를 표시한다. | [#32](https://github.com/Team-GRiGO/GRiGO/issues/32) |
| RESTORE | 공개 이력에서 정상 버전 복원과 재적용 | 미리보기만으로 공개되지 않는다. 기존 세대 변경을 거절하고 동일 URL에서 복원본과 새 버전 이력을 확인한다. | [#111](https://github.com/Team-GRiGO/GRiGO/issues/111) |
| TOKEN | 호출별 토큰 원천 기록과 운영 집계 연동 | 세 호출 중 확인 둘의 입력 1600과 출력 400은 2000토큰과 미확인 한 건이다. 프롬프트와 인증값을 저장하지 않는다. | [#71](https://github.com/Team-GRiGO/GRiGO/issues/71) |
| ADMIN | 기존 관리자 접근 설정과 Cognito 전환 검증 | 일반 창업자·모의 세션·MFA 미완료·구형 로그인 접근 차단을 증빙한다. | [#155](https://github.com/Team-GRiGO/GRiGO/issues/155) |
| AIENV | 생성 부하와 모델별 비용 한도 확인 | 5·10계정의 대기와 중복 비용을 대조하고 중단 기준과 예산 승인 기록을 남긴다. | [#109](https://github.com/Team-GRiGO/GRiGO/issues/109) |
| OPS | 관리자 작업 제어와 지원 요청 처리 | 읽기 전용의 변경은 거절되고 동시 요청은 한 번만 처리된다. 고객 원문은 집계와 감사 로그에서 제외한다. | [#200](https://github.com/Team-GRiGO/GRiGO/issues/200) |

### 회귀 확인

이슈마다 변경한 커밋, 확인한 환경과 실행 ID, 원본과 관측값, 실패 또는 미실행 이유를 남긴다. 게시·거래 변경은 마지막 정상본, 원장 대조와 복원 결과를 확인한다. 배포 성공과 실사용 검증을 별도로 기록한다.
