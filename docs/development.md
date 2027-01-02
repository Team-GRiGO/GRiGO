# 개발 안내

GRiGO를 개발하는 사람을 위한 문서입니다. 서비스 소개와 사용법은 [README](../README.md)에 있습니다.

[시작하기](#시작하기) · [컴포넌트 받기](#컴포넌트-받기) · [API와 예제](#api와-예제) · [창업자 로그인 시험](#studio-창업자-로그인-시험) · [운영팀 API](#운영팀-api) · [공개 화면 주소](#공개-화면-주소) · [이전 공개본 복원](#이전-공개본-복원--로컬-관리-api) · [합치기 전 점검](#합치기-전-점검) · [EC2 배포](../infra/ec2/README.md)

각자 개발 PC에서 같은 소스와 합성 데이터를 사용한다. 시작할 때 AWS 계정, 소셜 로그인 키, LLM 키, Docker가 필요 없다. 로컬 기본 설정에서는 인증·생성·분석·공개를 모의로 실행한다. 실제 고객 데이터와 비밀 키를 넣거나 서버를 외부에 공개하지 않는다.

## 시작하기

Node.js 22.14 이상 22.x 권장 버전은 .nvmrc에 있다. Python 3.12와 uv를 준비한다. ZIP은 먼저 풀고 package.json이 있는 루트에서 아래 명령을 실행한다. Windows PowerShell 기준이며 macOS와 Linux에서는 npm.cmd를 npm으로 바꾼다.

```powershell
npm.cmd ci
npm.cmd run setup
npm.cmd run dev
```

첫 두 줄은 설치다. setup은 uv sync --frozen을 실행한다. FE 단독 개발은 첫 줄만 설치하면 된다. 통합 실행 대신 아래에서 자신의 명령 하나를 골라도 된다. 종료는 Ctrl+C다. 한 PC에서는 같은 포트를 쓰는 모드를 동시에 실행하지 않는다. Python 파일을 수정한 뒤에는 해당 명령을 재시작한다.

| 담당 | 루트 명령 | 바로 확인할 것 |
|---|---|---|
| FE | npm.cmd run dev:fe | [제작·보고](http://127.0.0.1:3000) 및 [공개본](http://127.0.0.1:3001/?site=founder-b) |
| BE1 | npm.cmd run dev:be1 | [관리 API](http://127.0.0.1:8000/docs)의 생성·AI 수정·상태·보고·시안 5개 |
| BE2 | npm.cmd run dev:be2 | [게시](http://127.0.0.1:8000/docs)와 [공개·인증](http://127.0.0.1:8001/docs) |
| Infra | npm.cmd run dev:infra | [V1](http://127.0.0.1:8080/) 및 [V2](http://127.0.0.1:8080/v2.html) |
| AI | npm.cmd run dev:ai | 터미널에 모의 생성 결과를 출력하고 정상 종료 |

**통합 확인** · npm.cmd run dev 실행 후 127.0.0.1의 3000에서 A 생성을 누른다. 별도 브라우저 프로필에서 창업자 B로 로그인하고 기존 공개본과 분석 화면을 확인한다. [분석 화면의 세 가지 질문](public/README.md#분석-화면-확인)을 보고 개선 시안을 비교한다. V2 적용 후 같은 공개 주소에서 제목 변경을 확인한다. A로 돌아가 AI로 문구를 수정하고 카드 순서와 제목을 직접 편집한 뒤 공개 링크를 연다. B의 내용과 숫자는 가짜 시험 자료이며 제품이 다루는 업종을 뜻하지 않는다.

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

기존 개발 PC에서도 이번 변경을 받은 후 위 명령을 한 번 더 실행한다. 승인 내역이 없거나 현재 잠금 파일과 다르면 섹션 생성을 접수하기 전에 503으로 멈춘다. 이때 생성 한도는 차감되지 않는다.

새 버전으로 바꿀 때는 컴포넌트 저장소의 main에 병합되어 S3에 올라간 뒤 아래 명령을 실행하고, 바뀐 `components.lock.json`을 develop으로 PR을 보낸다.

```powershell
git -C ../GRiGO-components fetch origin
.venv\Scripts\python.exe -X utf8 scripts/components.py ../GRiGO-components --pin origin/main
```

공용 사진을 바꾸는 경우 비공개 검토 폴더의 `catalog.json`과 `hold.json`을 먼저 확인한다.
위 명령에 `--photo-review <검토 폴더>`를 추가하면 사진 ID·경로·내용과 출처 기록을 대조한다.
사진과 원문을 제외한 승인 수량과 체크섬만 공개 잠금 파일에 기록한다.
같은 파일의 출처를 복구한 경우에도 보류한 ID는 제외한다.
출처·사용 권리 판단은 담당자 검토가 필요하다. 배포 전에 기존 공개 페이지에서
보류 사진을 참조하는지 확인하고 해당 페이지에 승인 사진으로 교체하거나 사진을 제거한다.

배포 서버에서는 승인한 사진만 받고 AI 선택 목록과 공개 파일을 함께 만든다.
두 화면을 빌드한 뒤 보존한 정적 파일까지 검사하고, 불일치하면 기존 서버를 유지한다.
개발 PC에서는 아래 명령으로 확인한다.

```powershell
npm.cmd run build
.venv\Scripts\python.exe -X utf8 scripts/components.py --check-export
```

현재 고정본은 `332 reviewed photos`가 정상이다. 서로 다른 업종 두 곳의 미리보기와
공개 화면에서 같은 사진이 보이고 출처 확인을 보류한 사진이 없는지 확인한다.
검사는 파일별 체크섬, 공개 대상 경로와 알려진 토큰 패턴을 다룬다.
이전 버전을 확인하려면 같은 검토 기준에서 `--pin <이전 커밋>`으로 다시 만들고
빌드와 검사를 반복한다. 사진 검토 기준까지 바뀌면 해당 버전에 맞는 검토 폴더도 지정한다.
비공개 검토 폴더와 `.local-data/component-release.json`은 커밋하지 않는다.

### 저장본 호환성 확인

EC2 배포에서 nginx 전환 직전과 새 주소 응답을 확인한 직후에 같은 서비스 계정으로
`python -E -s -m scripts.check_saved_components`를 실행한다. 현재 공개본, 추가 페이지,
초안, 편집 원본, 생성 결과, 게시 이력과 복원 입력을 검사한다. 퇴역한 섹션이나
해당 섹션을 가리키는 링크가 남으면 비공개 이력도 포함해 전환을 막는다.
DB를 생성하거나 내용을 바꾸지 않는다. 외부 정적 게시 폴더를 쓰면
보류한 파일이 남아 있거나 파일 내용이 달라도 전환을 막는다.

저장소 전환은 별도 작업이다. 배포 도중에는 전환하거나 복구하지 않는다.

- `/etc/systemd/system/grigo-web@.service.d/90-rds-required.conf`가 없으면
  `alpha.env`의 절대 경로 `GRIGO_DATA` 아래 SQLite만 읽는다.
- 전환 표시가 있으면 앱 기동 전에도 한 차례 검사한다. systemd가 `alpha.env` 다음에
  `rds.env`를 읽고 #135의 control 계정으로 읽기 전용 트랜잭션을 연다.
  공개 데이터만 보이는 runtime 계정으로는 이전 초안과 복원 이력을 검사할 수 없다.
  권한은 그대로 두고 환경 파일을 셸에서 열거나 비밀값을 명령 인수에 쓰지 않는다.
- 직접 실행해도 전환 표시와 설정이 다르면 중지한다. 전환 후 지원 모듈·설정·인증서가
  없거나 DB 조회에 실패해도 이전 SQLite로 돌아가지 않는다. nginx를 이전 포트로
  되돌릴 때는 실패한 점검을 다시 요구하지 않으며 저장소 전환 표시도 바꾸지 않는다.

Snoopykid는 격리 서버에서 설정 누락 시 새 버전 기동 차단, 정상 설정에서 두 포트의
공개본과 비공개 복원 이력 검사, 전환 직후 점검 실패 시 기존 포트 복귀를 확인한다.
로컬 시험은 실제 systemd·SSM·RDS 인증서 및 네트워크를 검증하지 않는다.

배포 기록에 실패가 보이면 서버에서 해당 버전의 `export-check.log`를 확인한다.
파일 검사 오류에는 앱과 상대 경로, 저장본 검사 오류에는 종류별 건수가 남는다.
현재 공개본과 게시 중인 추가 페이지에서 미승인 사진이 발견되면 전환을 중단한다.
비공개 초안·과거 생성 결과·공개 이력에서는 종류별 경고 건수만 기록한다.
현재 비공개 초안에서는 보류 사진을 그대로 두고 글을 직접 수정해 저장할 수 있다.
메인은 같은 작업, 추가 페이지는 같은 경로의 최신 저장본을 기준으로 같은 섹션 ID와
같은 칸의 동일한 사진만 유지한다. 삭제한 사진을 이력에서 되살리거나 다른 칸에
복사하면 거절한다. 직접 고른 사진도 같은 규칙을 따른다. 추가 페이지는 목록 전체의
버전을 먼저 대조한다. 직전 저장의 응답을 잃어 같은 내용을 다시 보낸 경우에만 한 단계
이전 버전을 허용하고, 이때도 사진 승인 정보를 다시 확인한다. 그 밖의 오래된 요청에는
`409 PAGES_CHANGED`를 반환한다. 승인 정보를 읽지 못하거나 승인된 파일이 바뀌어도 저장을 막는다.
AI의 사진 후보에서 보류 사진을 빼고 수정 결과를 검사한다. 모든 보류 사진이
교체되기 전에는 AI 결과 저장과 게시·재공개·복원을 거절한다.
보류 사진이 있을 때 ‘맨 위 사진을 바꿔줘’처럼 범위를 한정하면 모델 호출과
한도 차감 전에 `409 STOCK_PHOTO_REPLACE_FIRST`와 해당 섹션 번호를 반환한다.
생성 원본에 포함된 사진이라면 Studio에서 선택을 풀고 ‘공용 사진을 모두 바꿔줘’라고 요청한다.
직접 고른 보류 사진은 AI 입력이나 공개에 다시 쓸 수 없다. ‘색과 사진 바꾸기’에서
해당 섹션의 다른 사진을 골라 ‘적용’을 누른 뒤 저장과 공개를 다시 확인한다.
현재 카탈로그가 지원하지 않는 이전 섹션이 남았다면 AI 작업을 접수하기 전에
`409 RETIRED_SECTION_MIGRATION_REQUIRED`로 중지한다. Studio는 관리자에게
섹션 변환을 요청하도록 안내한다. 변환 전까지 같은 요청을 반복할 필요가 없다.
과거 사진을 다시 저장·게시·복원할 때는 현재 승인본과 파일 내용을 확인한다.
미승인 또는 파일 불일치는 `409 STOCK_PHOTO_UNAVAILABLE`, 승인 정보를 읽을 수
없는 경우는 `503 STOCK_PHOTO_CHECK_FAILED`로 거절한다. 추가 페이지에서 보류 사진을 발견하면 코드 뒤에 경로와 섹션 순서를 붙인다(예시 `STOCK_PHOTO_UNAVAILABLE:about:1,3`). 현재 공개본과 이전 이력은
그대로 유지한다. 승인된 다른 버전을 선택하거나 사진 사용 권리 검토 후 다시 고정한다.

격리된 시험 자료에서 JSZeroDev와 ozdot은 보류 사진이 있는 메인 초안의 문구를
수정하고 새로고침해 저장을 확인한다. 공개는 사진 교체 전까지 거절돼야 한다.
how-to-song은 이전 섹션이 남은 초안에서 변환 안내가 보이고 모델 호출과 한도
차감이 없는지 확인한다.
과거 이력을 지우거나 보류 파일을 복사해 통과시키지 않는다.
분리 DB 시험에서는 워커가 방문자 화면에 이미 반영한 게시의 완료 기록을
사진 승인 변경 후에도 한 번만 확정한다. 이때 재전달하지 않는다.
새 게시와 복원은 현재 승인 내역을 다시 검사한다.
검사 사이의 저장이나 기존 프로세스의 늦은 쓰기까지
차단하는 기능은 없으므로 전환 전 제작·게시 작업을 마친 뒤 다시 확인한다.
서버의 실제 저장본과 전환·복구는 운영 승인 후 별도로 검증한다.

서버가 S3를 읽으려면 AWS 관리자가 `infra/ec2/aws-components.sh <인스턴스 ID>`를 먼저 한 번 실행해야 한다.

받은 컴포넌트로 페이지를 만들려면 `GRIGO_SECTIONS`를 `1`로 둔다. 새 페이지마다 코드가 섹션 구성을 새로 뽑고 AI는 글을 쓴다. 두지 않으면 제목·글·카드·버튼으로 된 기존 화면을 만든다. 배포 서버에서는 켜져 있고, 끄려면 서버 환경 파일에 `GRIGO_SECTIONS=0`을 적고 다시 시작한다. 이미 만든 페이지는 만들 때의 형식 그대로 보인다.

```powershell
$env:GRIGO_SECTIONS="1"; npm.cmd run dev
```

## API와 예제

[관리 OpenAPI](../packages/contracts/control.json) · [공개 OpenAPI](../packages/contracts/runtime.json) · [A 출력 스키마](../packages/contracts/landing.json) · [공통 데이터](../fixtures/demo.json) · [요청 본문](../fixtures/requests.json)

관리 API의 경로 앞에는 `/v1/sites/{siteId}/`가 붙는다. Swagger의 Authorize에는 founder-a용 dev-a 또는 founder-b용 dev-b를 입력한다. HTTP 헤더 예시는 `Authorization: Bearer dev-a`다. 쓰기마다 Idempotency-Key를 보내며 같은 요청의 재전송에만 키를 재사용한다.

| 요청 | 입력과 확인 |
|---|---|
| POST questions | 페이지를 만들기 전에 물을 것. 본문은 generate 예제와 같다 → 200 questions(최대 5개, 예상 대답은 options). 물을 것이 없거나 모의 모드면 빈 목록, 페이지 요청이 아니면 errorCode가 NOT_PAGE_REQUEST. 모델을 부르며(최대 30초) 실패하면 502, 사이트별 동시 2건, 서비스 전체 동시 10건이나 하루 한도를 넘으면 429. 하루 한도는 GRIGO_DAILY_JOB_LIMIT과 같은 수로 따로 센다. 실패하면 묻지 않고 generations를 보내면 된다 |
| POST generations → GET generations/{jobId} | A의 generate 예제 → 202 running → succeeded 또는 failed. 실제 AI 모드에서 요청에 빠진 정보가 있으면 succeeded에 questions(최대 3개) 포함. 만들기 전에 물어봐서 asked: true를 보냈으면 넣지 않는다. 실패 입력은 mock:fail. errorCode는 GENERATION_FAILED(모델 오류 또는 미확인 전송), INVALID_OUTPUT(형식 오류), GENERATION_TIMEOUT(기본 모델 호출 상한 300초 초과 또는 복구 입력이 없는 작업의 임대 만료). 임대는 15초마다 갱신한다. 마지막 갱신 후 45초가 지나면 입력을 보존한 작업은 복구를 기다린다. 임대와 입력이 없는 이전 작업은 접수 후 기본 130초 기준을 유지한다. |
| POST generations/{jobId}/edits → GET generations/{새 jobId} | A의 완성된 jobId와 edit 예제 → 202 running과 새 jobId → succeeded의 spec과 revision 1. 처리하지 못한 내용이 있으면 reason 포함. spec은 화면의 현재 페이지 전체, selected는 고른 블록 id(선택). 오래된 revision이나 완성되지 않은 작업은 409, 원본에 없는 블록은 422. 실패해도 원본 작업은 그대로이며 errorCode와 mock:fail은 생성과 같다 |
| POST generations/{jobId}/cancel | 실행 중인 생성이나 수정을 멈춘다. 본문과 Idempotency-Key는 없다. 200으로 작업의 최종 상태를 반환하며 취소되면 failed와 CANCELLED, 이미 끝난 작업은 그 결과 그대로다. 다시 보내도 같다. 없는 작업은 404. 취소한 뒤 도착한 결과는 버린다. 이미 시작한 모델 호출은 끊지 않고, 취소와 거의 동시에 시작되는 호출은 막지 못할 수 있어 그 비용은 든다. 다시 만들 때는 새 Idempotency-Key를 쓴다 |
| GET draft | 편집할 수 있는 사이트의 현재 초안 하나. jobId·spec·version·savedAt과 현재 revision을 반환한다. 다른 탭의 공개본을 확인하고 내 초안을 선택해 저장했다면 baseRelease도 반환한다. 자동 저장·채팅 수정·재공개에 같은 값을 쓴다. 생성·수정 실패, 취소, 처리 중 다른 탭의 공개 시 기존 초안을 유지한다. 초안이 없으면 404 |
| POST draft | saveDraft 예제 → 200과 새 version. 초안이 없으면 0, 그 뒤에는 마지막으로 받은 version을 보낸다. 본문이 같아도 선택한 baseRelease가 달라지면 version이 오른다. 같은 선택의 재전송은 번호가 오르지 않는다. 다른 탭의 저장, 오래된 revision이나 baseRelease, 미완성 작업은 409다. 없는 작업은 404, 원본에 없는 블록은 422 |
| GET report → GET reports/report-b-01/proposal | B의 고정 집계와 개선 시안. 실제 AI 모드에서 시안을 처음 조회하면 AI가 한 번 만들어 저장하고(최대 25초, 일일 작업 한도에 포함) prepared false와 title·reason·about을 함께 반환한다. 이미 적용한 시안은 모의 모드로 바꿔도 공개본과 일치하는 저장본을 우선한다. 저장된 시안이 없으면 모의 모드, AI 실패, 한도 초과에 사전 제작한 시안(prepared true)을 반환한다. 수치에서 이탈 원인을 단정하지 않는다 |
| GET report (A) | 실제로 모은 방문 기록의 집계(synthetic=false). 공개 중이 아니면 404. 모두 하루의 사람 수이고 날짜는 한국 시간이다. cta와 reach는 지금 공개본의 기록만 세고, 어제 같은 공개본의 기록이 있을 때만 before를 준다. 시안(proposal)은 아직 B에만 있다 |
| GET collect, POST collect | 방문 기록을 모을지. 처음에는 true. collect 예제를 보내면 다시 공개하지 않아도 바로 적용되고 이미 모은 기록은 남는다. 같은 값을 다시 보내도 같아 Idempotency-Key가 없다 |
| GET forms, POST forms | 신청을 받을지. 처음에는 false. 본문은 {"open": true}이고 다시 공개하지 않아도 바로 적용된다. 실제 로그인을 쓰는 서버는 GRIGO_FORMS=1과 GRIGO_FORWARDED_HOPS가 모두 없으면 켤 때 503이다. Idempotency-Key가 없다 |
| GET customers, POST customers | 방문자 로그인을 받을지. 본문은 {"open": true}이고 바로 적용된다. 처음에는 false다. B는 배포 점검에 쓰여 항상 true이고 바꾸면 403이다. 끄면 새 로그인은 403이고 이미 로그인한 방문자도 로그아웃 상태로 본다. 회원 번호는 남는다. 실제 로그인을 쓰는 서버는 GRIGO_CUSTOMERS=1과 GRIGO_FORWARDED_HOPS가 모두 없을 때 켜기가 503이다. Idempotency-Key가 없다 |
| GET booking, POST booking | 예약을 받을지. 처음에는 false다. 방문자 로그인이 꺼져 있으면 켤 때 409(LOGIN_CLOSED)다. 예약이 켜져 있거나 앞으로의 회차에 예약이 있으면 거꾸로 POST customers로 로그인을 끌 수 없다(409 BOOKING_NEEDS_LOGIN). 실제 로그인을 쓰는 서버는 GRIGO_BOOKING=1과 GRIGO_FORWARDED_HOPS가 모두 없으면 켤 때 503이다 |
| GET booking/sessions, POST booking/sessions, POST booking/sessions/{sessionId} | 시작 전인 회차 목록, 만들기, 고치기. 본문은 {title, startsAt, endsAt, capacity}이고 closesAt(예약 마감), cancelUntil(취소 기한), open은 선택이다. 시각에는 시간대가 있어야 한다. 만들 때만 Idempotency-Key를 보낸다. 고칠 때는 모든 값을 보낸다. 예약자가 있으면 정원을 예약 수보다 줄이거나 제목·시각·취소 기한을 바꿀 수 없다(409) |
| POST booking/proposal | {request}에 적은 말에서 AI가 반복 조건을 읽고 서버가 날짜를 계산해 회차를 제안한다. 저장하지 않는다. 말하지 않은 제목은 빈 글자, 끝과 정원은 null이다. 한 번에 60개까지다. 하루 횟수는 폼 제안과 함께 센다. AI 응답을 쓸 수 없으면 502 |
| POST voice/proposal | {request, spec, config}에 적은 말로 AI가 설문·리뷰 설정을 제안한다. spec은 화면의 페이지, config는 화면의 설정이고, 없거나 리뷰와 설문이 둘 다 꺼져 있으면 뺀다(둘 다 끈 채 보내면 422). 저장하거나 공개하지 않고, 받은 답변과 리뷰는 AI에 보내지 않는다. 답은 {config, reason}이고 값이 없는 쪽은 빠진다. reason은 만들 수 없는 것이 있을 때의 이유다. 하루 횟수는 폼 제안과 함께 센다. AI 응답을 쓸 수 없으면 502 |
| GET bookings | 받은 예약을 최신순으로 50건씩. 더 있으면 next를 before로 보낸다. 회차 내용은 예약할 때 그대로다. cancelledBy는 취소한 쪽(member, founder)이고 취소하지 않았으면 null이다 |
| POST bookings/{bookingId}/cancel | 창업자의 예약 취소. 방문자의 취소 기한과 상관없이 시작 전까지 되고, 시작했으면 409(SESSION_STARTED)다. 되돌릴 수 없다. 이미 취소한 예약이면 먼저 취소한 결과를 200으로 준다. 예약자에게 알림은 가지 않는다 |
| GET catalog/items, POST catalog/items, POST catalog/items/{itemId} | 상품·서비스 전체 목록(숨긴 것 포함, 최신순), 만들기, 고치기. 본문은 {name, price}이고 description, category, image, visible은 선택이다. 고치기는 모든 값을 바꾼다. price는 원 단위 정수, image는 POST files?purpose=editor로 올린 사진의 asset_upload_{fileId}다. 만들 때만 Idempotency-Key를 보낸다. 다시 공개하지 않아도 바로 적용된다. 사이트마다 200개까지(409 ITEM_LIMIT)이고, 사진은 페이지 사진과 합쳐 50장까지다 |
| POST catalog/items/{itemId}/remove | 상품을 완전히 지운다 → 204. 다시 보내도 204다. 잠시 숨기려면 visible을 false로 고친다 |
| GET ordering, POST ordering | 주문을 받을지. 처음에는 false다. 방문자 로그인이 꺼져 있으면 켤 때 409(LOGIN_CLOSED)이고, 주문을 받거나 대기 중인 주문이 있는 동안에는 로그인을 끌 수 없다(409 ORDERS_NEED_LOGIN). 실제 로그인을 쓰는 서버는 GRIGO_ORDERS=1과 GRIGO_FORWARDED_HOPS가 모두 없으면 켤 때 503이다 |
| GET ordering/stock, POST ordering/stock/{itemId} | 상품마다 지금 더 팔 수 있는 수량. 살아 있는 주문이 잡은 수량은 이미 빠져 있다. null이면 아직 팔지 않는 상품이다. 본문은 {left, was}이고 was에는 화면에서 본 값을 보낸다. 그사이 주문이 들어왔거나 같은 요청이 이미 저장돼 값이 달라졌으면 409(STOCK_CHANGED)이고, 다시 읽어 확인한다. 0은 지금 남은 수량이 없다는 뜻이다. 대기 주문이 취소되거나 만료되면 그만큼 다시 팔린다. 판매를 완전히 멈추려면 상품을 숨긴다 |
| GET orders, GET orders/{orderId} | 사이트의 주문 목록(최신순 50건, 더 있으면 next를 before로 보낸다)과 한 건. ?status=waiting·cancelled·expired로 거른다. 이름과 가격은 주문할 때 그대로다. canCancel이 true일 때만 취소할 수 있다. 주문을 끈 뒤에도 볼 수 있다 |
| POST orders/{orderId}/cancel | 대기 중인 주문을 취소하고 재고를 한 번만 돌려준다. 본문과 키는 없다. 이미 취소되거나 만료된 주문은 그대로 200으로 주므로 응답을 못 받으면 다시 보낸다. 방문자와 동시에 취소하면 먼저 처리된 쪽이 cancelledBy(member, founder)에 남는다. 방문자에게 알림은 보내지 않는다 |
| POST submissions/{submissionId} | 신청의 상태를 {status}로 바꾼다. received(접수됨)와 done(처리함)을 오갈 수 있다 |
| GET submissions | 받은 신청을 최신순으로 50건씩. 더 있으면 next를 before로 보낸다. 항목 이름은 신청할 때의 폼 그대로다. 폼을 바꾸거나 페이지를 되돌려도 남는다 |
| POST releases → GET releases/{requestId} | BE2 단독은 publishA 또는 publishB 그대로 사용. 통합 A는 실제 jobId·revision·편집 spec 사용. 공개에 성공하면 revision이 1 오르고 GET generations는 공개한 편집본을 반환한다. 다시 공개할 때는 새 revision을 보내며 이전 revision은 409다. B는 선택 후 적용할 때만 게시. 이력이 없는 구버전 B도 기존 공개본이 fixtures/legacy-b.json의 v2와 일치하면 해당 예시의 신청 코드 안내 시안을 사용한다. V1 내용을 V3로 복원하면 시안을 다시 조회해 새 baseRelease(v3)와 새 Idempotency-Key로 V4를 적용한다. 이전 V1 기준 요청은 새 키로 보내면 409다. 202 pending 후 live 또는 failed까지 조회 |
| GET /sites/{siteId} | 8001 공개 API에서 B의 최신 releaseId와 내용을 확인한다. 복원도 새 번호를 발급한다. A는 첫 게시 전 404. collect가 true일 때만 공개 페이지가 방문 기록을 보낸다. login은 방문자 로그인을 받을 때만 true로 오고, 그때만 공개 페이지 위에 로그인 버튼이 나온다 |
| POST /sites/{siteId}/events | 8001에서 event 예제 → 204. 로그인과 Idempotency-Key는 없고 같은 eventId는 한 번만 저장한다. 방문 기록을 끔 403, 공개본 없음 404, 예전 releaseId 409, 없는 blockId나 형식 오류 422, 사이트별 하루 5만 건 초과 429 |
| POST /sites/{siteId}/submissions | 8001에서 {formVersion, answers: {항목 id: 값}, consent: true}와 Idempotency-Key → 201 submissionId. formVersion은 GET /sites/{siteId}가 신청을 받을 때만 준다. 같은 키와 내용은 처음 결과를 돌려준다. 끔 403, 폼 없음 404, 폼이 바뀌었거나 같은 키로 다른 내용 409, 틀린 답 422(detail.fields에 항목별 안내), 한 사람이 10분에 5건이나 사이트가 하루 300건을 넘으면 429 |
| GET /sites/{siteId}/booking | 8001에서 지금 예약할 수 있는 회차와 남은 자리. 예약을 받지 않으면 open이 false다 |
| POST /sites/{siteId}/bookings | 8001에서 로그인한 뒤 {sessionId, sessionVersion, answers: {name, phone}, consent: true}와 Idempotency-Key → 201. 한 사람이 회차마다 한 자리다. 로그인 안 함 401, 끔 403, 회차 없음 404, 409는 SESSION_FULL·SESSION_CLOSED·SESSION_CHANGED·ALREADY_BOOKED, 틀린 답 422, 10분에 5건 초과 429 |
| GET /sites/{siteId}/bookings, POST /sites/{siteId}/bookings/{bookingId}/cancel | 8001에서 본인 예약 목록과 취소. 예약이나 공개를 끈 뒤에도 취소할 수 있다. 여러 번 취소해도 결과가 같다. 취소 기한이 지나면 409(CANCEL_CLOSED) |
| GET /sites/{siteId}/catalog | 8001에서 상품·서비스 검색. q(모든 단어가 이름·설명·분류에 있어야 함), category, minPrice, maxPrice를 함께 적용하고 sort는 new·priceAsc·priceDesc·name이다. 24개씩 주고 더 있으면 next를 offset으로 보낸다. categories는 조건과 상관없이 보이는 상품 전체의 분류다. 숨긴 상품은 개수에도 들어가지 않는다 |
| GET /sites/{siteId}/catalog/{itemId} | 8001에서 상품 하나. 숨겼거나 지웠거나 다른 사이트의 상품이면 404다. 보이는 상품이 있을 때만 GET /sites/{siteId}에 catalog: true가 온다 |
| GET /sites/{siteId}/ordering | 8001에서 지금 주문할 수 있는 상품과 남은 수량. 목록에 없는 상품은 팔지 않는다. 주문을 받지 않으면 open이 false다 |
| POST /sites/{siteId}/orders | 8001에서 로그인한 뒤 {items: [{itemId, quantity, price}], answers: {name, phone}, consent: true}와 Idempotency-Key → 201. price는 방문자가 본 값이며 비교에만 쓰고, 금액은 서버가 계산한다. 재고를 30분 동안 잡아 두며 하나라도 모자라면 전부 거절한다. 상품은 20종, 각 99개까지다. 로그인 안 함 401, 끔 403, 409는 ITEM_UNAVAILABLE·PRICE_CHANGED·OUT_OF_STOCK, 10분에 5건 초과 429. 결제는 아직 없어(#187) 모든 주문은 취소되거나 만료된다 |
| GET /sites/{siteId}/orders, POST /sites/{siteId}/orders/{orderId}/cancel | 8001에서 본인 주문 목록과 취소. 상품 이름과 가격은 주문할 때 그대로다. status는 waiting, cancelled, expired이고 cancelledBy는 취소한 쪽(member, founder)이다. 여러 번 취소해도 재고는 한 번만 돌아오고, 이미 만료된 주문은 그대로 준다 |
| GET /auth/{provider}/start | 8001에서 kakao 또는 google 선택. 네이버는 후속 기능으로 기본 비활성화. ?deny=true로 거절 시험. 모의 callback 이후 3001로 이동하므로 BE2 단독은 리다이렉트와 쿠키를 확인하고 같은 브라우저에서 /auth/me 조회. POST /auth/logout으로 종료. 세 주소 모두 ?site={siteId}로 사이트를 고르고 없으면 founder-b다. 로그인은 사이트마다 따로다. 공개본이 없는 사이트는 404, 로그인을 끈 사이트는 403, 형식이 틀린 siteId는 422. 브라우저로 연 404와 403은 그 사이트의 ?loginError=1로 돌아간다 |

상품·서비스는 방문자 화면의 `?site={siteId}&products=1`에서 검색하고 `products={itemId}`에서 상세를 본다. 검색 조건도 주소에 남아 링크로 나눌 수 있다. 보이는 상품이 있으면 공개 페이지 메뉴에 `상품·서비스`가 나온다. `*.grigo.site` 정적 공개본에는 아직 없고, 창업자 관리 화면도 아직 없어 위의 관리 API로 등록한다.

화면에서는 Studio 편집 화면의 `예약 받기`(좁은 화면은 채팅의 같은 이름 칩)에서 방문자 로그인과 예약 접수를 켜고, 회차와 예약한 사람을 관리한다. 예약을 켠 사이트의 공개 페이지에는 맨 위 줄에 `예약하기`가 나온다. 신청 폼이 없으면 페이지의 신청 버튼도 예약 창을 연다. 날짜와 시간은 보는 기기와 상관없이 한국 시간이다. 로그인한 방문자는 맨 위 줄의 `내 예약`에서 본인 예약을 보고 취소한다. 예약 접수를 멈춘 사이트에서는 예약한 적이 있는 방문자에게만 나온다. 공개를 내린 사이트에 시작하지 않은 예약이 남아 있으면 GET /sites/{siteId}의 503에 bookings: true가 오고, 점검 중 화면의 `내 예약 확인`으로 로그인해 취소할 수 있다. 창업자는 `예약 받기`의 예약한 사람 목록에서 취소한다.

생성과 수정은 소유자 한 명의 모든 사이트를 합쳐 동시에 2건, 서비스 전체에서 20건까지 받는다. 한도를 넘어 429로 거절된 요청은 하루 횟수를 쓰지 않는다. 같은 관리 API 프로세스에서 취소된 작업은 임대가 만료돼도 AI 호출이 끝날 때까지 자리를 차지한다. 다른 프로세스의 실행 여부는 DB 임대로만 판단한다. 이 때문에 소유자 한도에 걸리면 `CANCELLED_JOBS_DRAINING`이 온다. 잠시 후 같은 요청을 다시 보낼 수 있다.

일일 한도는 한국 시간 자정에 초기화한다. 승인한 팀원 전용 EC2에는 임의의 기본값을 넣지 않는다.
실제 AI와 창업자 OAuth를 모든 계정에 열려면 아래 두 값을 모두 0 이상의 정수로 정해야 한다.
누락되거나 잘못된 값이 있으면 복구 작업이 시작되기 전 관리 API의 기동이 중단된다.
0은 새 요청 거절을 뜻한다. 값을 넣어도 팀원 제한은 풀리지 않는다.

| 설정 | 세는 범위 |
|---|---|
| `GRIGO_DAILY_JOB_LIMIT` | 한 소유자에게 속한 사이트를 합산한다. 생성·수정·시안이 한 묶음이고 사전 질문과 폼 제안에는 같은 한도를 각각 따로 적용한다. |
| `GRIGO_DAILY_TOTAL_JOB_LIMIT` | 같은 DB를 쓰는 모든 소유자의 세 묶음을 합산한다. 여러 프로세스가 있는 경우 모든 프로세스에 같은 값을 설정한다. |

이미 접수한 생성·수정의 동일 키 재전송과 작업 복구는 새 횟수를 쓰지 않는다.
실제 모델은 작업 하나에 여러 번 호출될 수 있다. `/v1/admin/usage`의 호출 수와 공급자 과금은 따로 확인한다.
처음 한도를 켜기 전에 횟수가 기록되지 않은 요청은 복원할 수 없다. 팀원 제한 해제는
별도 승인 후 모든 서버에 한도를 적용한 다음 한국 시간으로 새 날짜가 시작된 뒤 검토한다.

아래 두 시험은 임시 DB와 응답을 지연시킨 모의 AI를 사용한다. 실행 중 공개 페이지도 조회한다.

```powershell
python -m pytest -q -s tests/test_job_limit.py::test_cancel_during_model_call_holds_one_of_two_slots_until_return tests/test_workspaces.py::test_generation_capacity_and_replays_across_owners
```

첫 시험은 정상 갱신, 갱신 누락으로 45초 임대가 만료된 경우, 만료 후 다른 프로세스가 실행 목록까지 정리한 경우를 비교한다. 모두 첫 작업은 즉시 `CANCELLED`로 표시된다. 같은 계정의 두 호출이 실행 중이면 세 번째 요청은 `429 CANCELLED_JOBS_DRAINING`이고 첫 호출이 끝나면 같은 요청을 202로 접수한다. 다른 계정은 전체 한도 안에서 계속 요청할 수 있다.

`python -m pytest -q tests/test_job_recovery.py -k "missed_heartbeat or late_reply or resumed_provider"`로 모의 응답을 늦추고 실행 임대를 만료시킨다. 같은 프로세스에서 호출이 끝나기 전에는 중복 실행하지 않는다. 입력과 원래 요청 기록이 남고 실행 소유권이 그대로인 미취소·미차단 작업만 늦은 응답을 임시 보관한다. 이전 작업자는 임대를 연장하거나 초안을 저장할 수 없다. 다음 복구 작업자가 같은 작업 번호로 응답을 검증하면 모델 호출 1회, 사용량 기록 1건, 초안 1건이 된다.

다른 작업자가 먼저 인수했거나 취소·차단한 경우 늦은 응답은 버린다. 전송 여부가 불명확하거나 이미 시도한 요청의 기록이 사라졌다면 자동 재전송을 막고 `GENERATION_FAILED`와 내부 사유 `MODEL_RESULT_UNKNOWN`을 남긴다. 새 요청은 `job-meta.lastModelIntent`에 마지막 전송 시도의 순번만 기록한다. 숫자가 없는 이전 작업도 기존 요청과 응답이 일치하면 재사용한다. 전송 기록과 순번을 모두 잃은 백업은 자동 복구를 보장할 수 없다. 배포를 되돌리기 전에 진행 중인 작업을 종료하고 DB를 보존한다.

계정별 부하 시험에서는 5명과 10명이 한 번씩 요청한다. 다른 탭에서 같은 키로 다시 보내면 같은 작업 번호가 나오고, 시험용 하루 한도를 1회로 설정해 다른 키는 429로 거절된다. `accounts`, `calls`, `replays`, `daily_429`가 각각 5 또는 10이면 정상이다. 시간은 로컬에서 요청을 보낸 후 모의 AI에 도달할 때까지의 최댓값과 공개 페이지가 200을 반환할 때까지의 밀리초다. 실제 모델 비용과 배포 환경 응답 시간은 따로 측정한다.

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

401은 인증 누락, 403은 다른 소유자, 404는 없는 리소스, 409는 키 재사용 충돌 또는 오래된 시안, 422는 입력 오류다.

A 편집본은 블록 삭제·재정렬·문구 수정을 허용한다. 하나 이상 남기고, 연결 대상을 지우면 해당 버튼도 삭제한다. 블록 추가·종류 변경·버튼 대상 변경은 422로 거절한다.

## Studio 창업자 로그인 시험

npm.cmd run dev:be2 실행 후 같은 브라우저에서 http://127.0.0.1:8000/v1/auth/google/start 또는 /v1/auth/kakao/start로 이동한다. 기본 Mock은 Studio 루트(3000)로 돌아온다. BE2 단독 실행 시 8000의 GET /v1/auth/me에서 프로필을 확인하고 POST /v1/auth/logout으로 종료한다. 두 요청은 쿠키를 포함한다. 취소 시험에는 시작 주소에 ?deny=true를 붙인다.

실제 연동 시험에는 관리 API에서 GRIGO_FOUNDER_AUTH_MODE=oauth, GRIGO_CONTROL_ORIGIN, GRIGO_STUDIO_ORIGIN과 제공자별 CLIENT_ID 및 CLIENT_SECRET을 설정한다. 콜백은 관리 API 원점의 /v1/auth/{provider}/callback이다. Studio 빌드에는 NEXT_PUBLIC_CONTROL_API와 NEXT_PUBLIC_FOUNDER_AUTH_MODE=oauth를 설정한다.

1. 각 사용자가 별도 브라우저 프로필에서 인증한 뒤 GET /v1/auth/me의 내부 userId를 확인한다. 제공자와 제공자 회원 ID로 사용자를 구분한다.
2. 서버 관리자는 사이트별로 확인한 내부 userId를 비공개 환경변수에 지정한다. 단일 값 또는 쉼표로 구분한 여러 값을 허용한다. 예를 들어 A의 구글·카카오 계정은 `GRIGO_FOUNDER_A_USER_ID=googleAId,kakaoAId`, B는 `GRIGO_FOUNDER_B_USER_ID=googleBId,kakaoBId`로 설정한다. 실제 /me 값으로 바꾼 뒤 기존 계정 DB를 유지하고 관리 API를 재시작한다.
3. GET /v1/auth/me의 siteId가 founder-a 또는 founder-b인지 확인한다. 등록하지 않은 계정은 null이고, 첫 생성 때 Studio가 POST /v1/auth/site를 불러 비공개 작업공간을 하나 만든다. 다시 불러도 같은 siteId를 반환하며 첫 공개 전에는 공개 페이지가 없다. 양쪽에 등록된 ID는 null이고 POST /v1/auth/site도 403이다. 관리 API는 세션 누락 시 401, 소유권 불일치 시 403을 반환한다.
4. (임시) `GRIGO_TEAM_USER_IDS`에 내부 userId를 쉼표로 넣으면 그 계정과 위의 A·B 계정만 관리 API를 쓸 수 있다. 다른 계정도 로그인과 /me 확인은 되지만 나머지는 403이다. 설정하지 않으면 로그인한 모두가 쓸 수 있고, 빈 값이면 A·B만 쓸 수 있다. EC2 서버는 설정하지 않아도 빈 값으로 본다. 방문자 로그인, 공개 페이지, 운영팀 API와 고정 답변만 하는 고객지원 채팅에는 적용하지 않는다.

모의 로그인에서는 기본적으로 Google은 A, 카카오는 B로 로그인한다. 두 창업자를 동시에 시험할 때는 쿠키가 분리된 브라우저 프로필 두 개(또는 일반 창과 시크릿 창)를 쓴다. 같은 프로필의 새 창은 마지막 로그인 세션을 공유한다.

- 다른 조합은 로그인 시작 주소에서 한 번씩 지정한다. 카카오 A는 `/v1/auth/kakao/start?mock_site=founder-a`, Google B는 `/v1/auth/google/start?mock_site=founder-b`를 사용한다. 실제 OAuth에서는 이 옵션을 거절한다.
- 기존 시험용 GRIGO_MOCK_FOUNDER_SITE는 무시한다. 세션 시험 시 dev-a/dev-b 헤더를 생략하고 쿠키를 포함한다. 모의 개발 토큰은 별도 API 시험용이다.

FE는 로그인 후 메인에서 프로필을 조회하고 사진이 null이면 기본 이미지를 표시한다. 로그아웃 POST 성공 후 로그인 화면으로 이동한다. 쿠키 기반 관리 API 요청에는 credentials: include를 사용한다.

### 운영팀 API

현황을 나눠 볼 때는 `GET /v1/admin/overview?limit=50&offset=0`으로 시작한다.
`limit`은 1~200이고 `offset`은 0부터 센다. `page`에 `offset`, `limit`, 전체 사이트 수
`total`, 다음 위치 `nextOffset`(마지막은 null), 전체 사이트 중 개별 중지 건수
`blockedCounts.ai`와 `blockedCounts.publish`를 담는다. 전체 중지 여부는 기존 `blocked`로 본다.
`limit`과 `siteId`를 같이 보내면 해당 사이트가 있는 페이지로 이동한다. 없는 사이트는 404다.
기존 쿼리 없는 호출은 `page` 없이 전체 목록을 돌려준다. 각 요청은 한 시점의 상태를 조회한다.
사이트가 추가되면 페이지 경계가 달라질 수 있어 제어 대상은 항상 사이트 ID로 확인한다.

실제 Studio에서 보려면 의존성을 설치하고 첫 터미널에서 `python -I scripts/review_admin.py`를 실행한다.
이 명령은 임시 DB와 모의 운영자 인증을 127.0.0.1:18210에서만 연다. 운영 계정은 쓰지 않는다.
두 번째 PowerShell에서 다음과 같이 실행한다.

```powershell
$env:NEXT_PUBLIC_CONTROL_API = 'http://127.0.0.1:18210'
$env:NEXT_PUBLIC_FOUNDER_AUTH_MODE = 'mock'
npm.cmd run dev -w @grigo/studio -- --hostname 127.0.0.1 --port 18211
```

[운영자 화면](http://127.0.0.1:18211/admin)에서 로그인하기를 누른다. 55개 사이트 중
끝자리가 52인 사이트는 AI가, 53인 사이트는 게시가 중지돼 있다. 작업 제어에서
53번 게시를 재개한 뒤 같은 사이트를 다시 선택해 상태를 확인한다. 다른 사이트와
전체 제어 설정은 유지된다. 두 터미널에서 Ctrl+C로 종료하면 임시 DB가 삭제된다.

배포 환경에서는 `/admin`에서 지정 운영자가 Cognito와 인증 앱 TOTP로 로그인한다. 기존 ID/PW 로그인과 `viewer`는 창업자 인증도 모의 모드인 로컬 테스트에서만 사용할 수 있다.

1. `.venv` Python으로 `python -m packages.admin_login <ID> admin`을 실행하고 비밀번호(12자 이상)를 입력한다. 조회만 할 계정은 `admin` 대신 `viewer`를 쓴다.
2. 출력된 한 줄을 관리 API의 `GRIGO_ADMIN_ACCOUNTS`에 넣고 재시작한다. 여러 계정은 쉼표로 잇는다. 비밀번호는 저장되지 않고 해시만 남는다. 이 값도 Git에 올리지 않는다.

비밀번호나 역할을 바꾸거나 계정을 지우고 재시작하면 기존 로그인도 끊긴다. 로그인은 8시간 유지된다. 같은 ID로 5번, 같은 접속 주소에서 20번 실패하면 15분 동안 429로 거절한다. ID를 아는 사람이 일부러 잠글 수 있으므로 `admin`처럼 짐작하기 쉬운 ID는 피한다.

| 요청 | 역할 | 내용 |
| --- | --- | --- |
| `GET /v1/admin/cognito/start` | 누구나 | Cognito 관리형 로그인으로 이동 |
| `GET /v1/admin/cognito/callback` | 누구나 | 인증 결과를 확인한 뒤 `/admin`으로 복귀. 지정 운영자에게만 세션 쿠키 발급 |
| `POST /v1/admin/login` | 로컬 모의 환경 | `{id, password}`. 성공하면 쿠키와 `{userId, role}`, 틀리면 401, 잠기면 429 |
| `POST /v1/admin/logout` | 누구나 | 로그아웃 |
| `GET /v1/admin/me` | 둘 다 | `{userId, role}` |
| `GET /v1/admin/overview` | 둘 다 | 내 역할, 전체 차단 상태, 사이트별 공개 상태·버전·차단 상태·작업 결과별 누적 건수. `limit` 생략 시 전체 목록, `?offset=0&limit=50`으로 페이지 조회 |
| `GET /v1/admin/tasks` | 둘 다 | AI 작업과 공개 작업 목록, 최신순. `siteId`, `kind`(`job`, `release`), `outcome`, `limit`(기본 50, 최대 200) |
| `POST /v1/admin/controls` | 관리자 | `{target: "ai" 또는 "publish", blocked, siteId, reason}`. `siteId`를 빼면 전체 사이트. `Idempotency-Key` 필요 |
| `GET /v1/admin/controls` | 둘 다 | 차단·재개 이력, 최신순 |
| `GET /v1/admin/usage` | 둘 다 | 기간별 AI 토큰 사용량, 추정 비용, 작업·호출 건수. `period`(`today`, `month`, `custom`, 기본 `today`), `custom`일 때만 `start`와 `end`(`YYYY-MM-DD`) |
| `GET /v1/admin/usage/calls` | 둘 다 | 작업 하나의 AI 호출 내역과 추정 비용, 호출 순서대로. `taskId`(작업 번호) 필수 |
| `GET /v1/admin/conversions` | 둘 다 | 기간별 로그인 완료율(`login`)과 첫 생성 접수 전환율(`firstGenerationAccepted`). `period`, `start`, `end`는 `GET /v1/admin/usage`와 같음 |
| `GET /v1/admin/aws-costs` | 둘 다 | 기간별 AWS 실제 비용. 직접 귀속과 서비스별 내역, 공유 전체, 태그 누락. `period`, `start`, `end`는 `GET /v1/admin/usage`와 같음 |
| `GET /v1/admin/traffic` | 둘 다 | 기간별·날짜별 랜딩 조회 수와 서비스별 API 요청 수, 수집 상태. `period`, `start`, `end`는 `GET /v1/admin/usage`와 같음 |
| `GET /v1/admin/incidents` | 둘 다 | `{asOf, mfaUntil, checkedAt, uncheckedSites, incidents}`. 공개 화면 장애의 상태·사유·복원 대상·처리 이력, 미해결 우선, 그다음 최신 발생순 최대 100건 |
| `POST /v1/admin/incidents/{id}/restore` | 관리자 | `{version}`으로 마지막 정상본 복원을 승인. `Idempotency-Key`와 5분 이내 MFA 필요. MFA가 없거나 지났으면 428, 상태나 공개본이 달라졌으면 409 |
| `POST /v1/support/requests` | 로그인한 창업자 | `{message, requestId}`로 직접 접수하고 요청 1건을 반환 |
| `GET /v1/support/requests` | 로그인한 창업자 | 본인 요청의 `id`, `message`, `replies`, `status`, `createdAt`을 최신순으로 반환 |
| `GET /v1/admin/support/requests` | 둘 다 | `id`, `status`, `assigned`, `version`, `createdAt`, `updatedAt`만 최신 접수순으로 반환 |
| `GET /v1/admin/support/requests/{id}` | 관리자 | 목록 필드와 원문 `message`, 답변 `replies`, 담당자 `assignee`, 처리 이력 `history`를 반환 |
| `POST /v1/admin/support/requests/{id}` | 관리자 | `{version, action, reply?, status?}`로 배정·해제(`assign`, `unassign`), 답변(`reply`), 상태 변경(`status`) 중 한 가지를 수행하고 최신 상세를 반환 |

로그인하지 않으면 401, 권한이 없으면 403이다. 전체와 사이트 중 하나라도 차단이면 창업자의 새 생성·AI 수정 또는 새 공개(복원 포함)를 503으로 거절한다. 이미 접수된 작업은 모델 호출 전이나 공개 전환 전에 `CANCELLED`, `PUBLISH_CANCELLED`로 끝나며 재개해도 다시 실행하지 않는다. 직접 편집, 공개 중인 페이지, 공개 내리기·다시 열기는 그대로 동작한다.

AI 사용량은 한국 시간 기준으로 오늘, 이번 달, 직접 지정한 기간을 조회한다. 직접 지정할 때는 시작일을 포함하고 종료일을 제외하며 최대 31일이다. `input`에는 캐시 토큰(`cacheRead`, `cacheWrite`)이 이미 들어 있고 `total`은 `input`과 `output`의 합이다. 입력 토큰 수를 확인하지 못한 호출은 확인된 캐시 토큰을 합계의 `input`에 더한다. 호출별 조회의 `input`은 `null`로 남는다. `unconfirmed`는 토큰 수를 일부만 확인했거나 확인하지 못한 호출 수이며, 10분이 지나도 결과가 없는 호출도 포함한다. 확인된 토큰 수는 합계에 더한다. `running`은 아직 결과가 없고 10분이 지나지 않은 호출 수다. `since`는 집계를 시작한 시각이며, 서버가 여러 대면 그중 가장 이른 시각이다. DB가 잠겨 저장하지 못한 기록은 서버 메모리에 두었다가 다음 저장이나 조회, 서버 정상 종료 때 저장한다. 그 전에 서버가 강제로 종료되거나 정상 종료할 때도 DB가 잠겨 있으면 사라진다. 이렇게 사라진 기록이 없다면 `since` 이후인데 `days`에 없는 날은 집계할 호출이 없던 날이다. 작업 번호가 없는 호출은 토큰 로그의 `task_id`로 조회한다. 모의 모드와 취소되어 보내지 않은 호출은 집계하지 않는다. 취소된 호출의 기록은 지우지 않고 조회에서만 제외하며, 저장한 기록은 자동으로 삭제하지 않는다.

`cost`는 조회할 때 `packages/costs.py`의 공식 단가와 고정 환율로 계산한 추정 비용(`usd`, `krw`)이다. 표준 등급으로 가정하며 세금, 카드사 환율, Fast 등급 요금을 넣지 않아 실제 청구액과 다르다. 토큰 수 네 가지(`input`, `cacheRead`, `cacheWrite`, `output`) 중 하나라도 모르거나, 캐시 토큰이 입력보다 많거나, 단가가 없는 모델의 호출은 금액을 계산하지 않는다. 이런 호출은 호출별 `cost`가 `null`이고 합계의 `unpriced`로 센다. 진행 중인 호출은 `unpriced`에 넣지 않는다. 오류로 끝난 호출도 토큰 수를 모두 알면 계산한다. 계산에 쓴 단가와 환율은 `basis`로 함께 반환한다.

새 환율은 `RATES`에, 새 모델이나 바뀐 단가는 `PRICES`에 날짜와 출처를 적은 줄로 추가한다. 호출한 날(KST)과 같거나 그 전인 줄 중 가장 최근 것을 쓰고, 첫 줄보다 앞선 호출에는 첫 줄을 쓴다. 기존 줄을 고치면 지난 금액이 바뀌므로 고치지 않는다.

AWS 실제 비용은 Cost Explorer의 `UnblendedCost`(USD)를 매일 09:00 KST(00:00 UTC)에 전월 1일부터 전날까지 다시 조회해 날짜별로 교체한다. 기본으로 꺼져 있고 `GRIGO_AWS_COSTS=1`일 때만 수집한다(응답의 `enabled`). 조회 요청마다 요금이 들고 권한과 태그 설정이 필요하므로 `infra/ec2/README.md`의 순서를 먼저 따른다. 날짜는 AWS가 집계하는 UTC 날짜이며, 선택한 기간의 날짜를 그대로 UTC 날짜로 조회한다. `Project=GRiGO`는 `direct`, `Project=Shared`는 나누지 않은 전체 금액인 `shared`, 태그가 없으면 `untagged`이고, 다른 프로젝트의 비용은 저장하지도 반환하지도 않는다. `estimated`는 AWS가 아직 확정하지 않은 날이 있다는 뜻이다. `covered`는 합계에 들어간 날, `pendingDays`는 Cost Explorer에 아직 나오지 않은 날 수, `uncollectedDays`는 수집한 적 없는 날 수이며, 포함된 날이 없으면 `totals`는 0이 아니라 `null`이다. 갱신에 실패하면 기존 값을 그대로 두고 `failed`를 표시하며 약 1시간마다 다시 시도한다. AI 추정 비용과는 더하지 않는다.

전환율도 한국 시간 기준 같은 기간 규칙으로 조회한다. 기록은 기본으로 꺼져 있고 서버에 `GRIGO_CONVERSIONS=1`을 설정해야 남는다(응답의 `recording`). 실제 로그인을 쓰는 서버는 `GRIGO_FORWARDED_HOPS`도 있어야 남는다. `entry=landing`이 붙은 로그인 시작은 지워지지 않는 기록을 만들므로 같은 주소에서 10분에 20건, 전체는 한국 날짜로 하루 2,000건까지만 기록한다. 넘어도 로그인은 막지 않지만 그 시도는 시작과 완료 모두에서 빠지고 첫 생성 집계의 계정으로도 잡히지 않으므로 그런 날의 수치는 실제보다 적다. 하루 한도에 이르면 서버 로그에 경고(`daily login start limit reached`)를 남긴다. 주소별 횟수는 프로세스 메모리에만 있어 재시작하면 초기화되고, 하루 한도는 유지된다. 꺼져 있던 동안은 집계되지 않으며, 중간에 끄면 그때 진행 중이던 로그인과 계정의 수치가 틀리게 남는다. 로그인 완료율은 랜딩의 로그인 버튼이 보내는 `entry=landing`이 붙은 시작만 시도로 세고, 성공이 기간 뒤에 나도 시작한 날에 넣는다. 배포 점검처럼 `entry`가 없는 요청과 방문자 로그인은 세지 않는다. 첫 생성 접수 전환율은 랜딩에서 시작한 로그인에 처음 성공한 계정 중 168시간 안에 첫 생성이 접수된 계정의 비율이다. 생성 권한이 있고 그 전에 접수된 생성이 없는 계정만 세며, 접수된 요청은 그 뒤 생성이 실패하거나 취소되어도 전환이다. 질문, 수정, 거절된 요청은 전환이 아니다. 집계 전에 가입해 이전 생성 여부를 알 수 없는 계정은 `accounts`에서 빼고 `unknown`으로 따로 센다. `rate`는 0과 1 사이 값이고 분모가 0이면 `null`, `status`는 `none`이다. 조회 기간이 아직 끝나지 않았거나, 결과를 기다리는 로그인(`pending`)이나 168시간이 지나지 않은 계정(`observing`)이 있으면 `status`가 `observing`이며 이때의 비율은 잠정값이다. 모두 정해지면 `final`이다. `since`는 집계를 시작한 시각이고, 기록한 적이 없으면 `null`이다.

랜딩 조회와 API 요청은 운영 게이트웨이(`infra/ec2/gateway.py`)에서만 세고 CloudWatch에 저장한다. 로컬 관리 API에서는 세지 않는다. 기본으로 꺼져 있고 서버에 `GRIGO_TRAFFIC_METRICS=1`을 설정해야 켜진다. 랜딩 조회는 `/`의 랜딩 문서가 200으로 열린 횟수이며 새로고침도 한 번으로 센다. 창업자 사이트, 정적 파일, HEAD, 로그인한 창업자, 배포 점검, 장애 점검은 세지 않는다. 창업자 세션 쿠키가 있는데 세션을 확인하지 못하면 세지 않는다. API 요청은 거절되거나 실패한 것도 포함하고 OPTIONS, HEAD, 정적 파일, 게시된 이미지는 뺀다. `services`는 `control`(관리 API), `public`(공개 API), `login`(창업자와 방문자 로그인), `admin`(운영자 API) 네 가지다. 장애 점검은 `X-GRIGO-Internal` 헤더에 `GRIGO_INTERNAL_TOKEN` 값을 넣어 보낸다. 게이트웨이와 점검 프로그램에 같은 값을 설정해야 집계에서 빠지며, 값이 다르거나 없는 외부 요청은 헤더가 있어도 센다. 배포 점검은 서버 안에서 포트로 직접 요청하므로 값이 필요 없다.

서버는 1분마다 값과 작동 신호를 함께 보내고 조회는 5분 단위로 합한다(62일 전에 시작하는 기간은 1시간 단위). 작동 신호가 있는 구간만 0으로 볼 수 있다. 끝난 지 3분이 지난 구간만 판단하며 같은 기간의 결과는 2분 동안 다시 쓴다. `status`는 정상 `ok`, 최근 한 구간이 빠진 `delayed`, 두 구간 이상 연속으로 빠진 `failed`, 조회 오류로 이전 값을 보여 주는 `stale`, 이전 값도 없는 `unavailable`, 아직 판단할 구간이 없는 `waiting`, 꺼진 `off`다. `missingMinutes`는 값이 빠진 시간이며 0으로 채우지 않는다. 기간이 끝나지 않았으면 마지막으로 모은 시각(`collectedAt`) 뒤의 빈 구간은 여기에 넣지 않고 `status`로 알린다. 늦게 도착한 값은 원래 시각에 더해져 누락이 줄어든다. 모은 구간이 없으면 값은 `null`이다.

현황의 `siteBlocked`는 해당 사이트에 직접 설정한 차단 값이고 `blocked`는 전체 차단까지 적용한 실효 값이다. 제어 요청이 같은 키와 내용으로 다시 오면 최초 결과를 반환하며 같은 키로 내용을 바꾸면 409다. 차단 값이 그대로인 요청은 성공해도 변경 이력을 추가하지 않으며 응답의 `before`와 `blocked`가 같다.

지원 요청은 창업자별 UUID `requestId`로 중복 접수를 막는다. 같은 식별자와 내용으로 재시도하면 기존 요청을 반환하며 같은 식별자로 내용을 바꾸면 409다. 관리자 변경에는 조회한 `version`이 필요하며 다른 변경이 먼저 적용되면 409다. 상태는 `open`, `in_progress`, `resolved`다. 관리자는 누구나 요청을 자신에게 배정하거나 다른 관리자에게서 넘겨받고, 배정을 해제할 수 있다. 누가 바꿨는지는 `history`에 남는다. 새 접수는 창업자마다 한국 시간 기준 하루 10건까지이고 넘으면 429다. 같은 요청의 재시도는 세지 않는다.

관리자 상세와 창업자 본인의 요청 목록에서 원문과 답변을 확인할 수 있다. 처리 이력에는 조치, 시각, 내부 운영자 ID, 변경 후 상태만 기록한다. 현황과 작업 목록은 페이지 내용, 생성 요청 문장, 회원 정보를 제외한다.

초안을 공개할 때 서버는 메인 페이지와 추가 페이지의 버튼이 여는 기능을 검사한다. 등록되지 않은 기능이 있으면 422 `UNKNOWN_FEATURE`로 거절하고 기존 공개본은 그대로 둔다. 이전 버전 복원과 다시 열기는 검사하지 않는다. 신청 버튼이 있는데 신청 폼이 없는 것은 막지 않고 Studio의 공개 확인 화면에서 알린다.

마켓 템플릿은 필요한 기능을 `modules`에 적는다. 서버가 아는 기능은 `customers`(방문자 로그인), `forms`(신청), `booking`(예약, 방문자 로그인 포함)이다. 마켓 목록의 `requirements`와 `GET /v1/sites/{siteId}/modules`는 기능마다 `ready`, `setup`(창업자가 `missing`의 `form`이나 `open`을 마쳐야 함), `unsupported`(등록되지 않았거나 서버에서 쓸 수 없음)를 알려준다. 받기와 복제는 기능을 켜지 않는다. 복제한 초안과 이를 AI로 수정한 초안은 모두 `ready`여야 공개되며, 아니면 422 `MODULE_NOT_READY`다. 신청이 필수인 템플릿은 신청 폼도 있어야 한다. 새로 생성한 페이지, 이전 버전 복원, 다시 열기에는 적용하지 않는다.

새로 공개하거나 다시 연 페이지는 점검 프로그램이 실제 공개 주소를 브라우저로 열어 버전, 각 부분의 표시, 신청 버튼을 확인한다. 자체 주소가 있는 사이트는 추가 페이지도 모두 확인하고 복원할 때 함께 되돌린다. 로컬에서는 서버와 공개 화면을 켠 뒤 `.venv` Python으로 `python -m workers.checks.main --loop`를 실행한다. `--loop`를 빼면 지금 점검할 것만 한 번 확인한다. 설치된 Chrome을 쓰려면 `BROWSER_CHANNEL=chrome`을 설정한다. 점검은 읽기 요청만 보내므로 방문이나 신청으로 기록되지 않는다. 점검 프로그램은 실행 중 약 30초마다 작동 시각(`checkedAt`)을 남기며, 운영자 화면은 이 시각이 없거나 5분 넘게 지나면 정상 대신 `점검 기록 없음`이나 `점검 중단`을 표시한다. 페이지를 열지 못했거나 점검이 5분 넘게 밀린 사이트는 `uncheckedSites`로 세고, 있으면 정상 대신 `N곳 점검 못 함`을 표시한다. EC2에서는 점검 서비스가 기본으로 꺼져 있으며 켜는 방법은 [EC2 안내](../infra/ec2/README.md#page-checker-181)에 있다.

점검에 실패하면 15초 뒤 다시 확인한다. 자체 주소가 있는 사이트는 DNS와 CDN 변경이 퍼질 시간을 두고 공개 60초 뒤 처음 점검하며, 공개 후 5분 동안은 페이지가 열리지 않거나 이전 버전이 보여도 실패로 세지 않고 1분마다 다시 확인한다. 내용이나 신청 버튼이 깨진 경우는 바로 실패로 센다. 두 번 실패하고 비교용 사이트는 정상이면 승인 대기 장애가 된다. 자동으로 복원하지 않으며, 관리자가 승인하면 점검을 통과한 이전 공개본을 새 세대로 공개하고 다시 확인해야 복구로 끝난다. 점검을 통과한 이전 공개본이 없으면 수동 조치가 필요하다. 복원 중 주소 전환이 5분 넘게 멈추면 점검 프로그램이 사이트마다 1분에 한 번까지 정리를 시도하고, 공개 주소가 바뀌지 않았으면 다시 승인을 기다린다. 이미 바뀌었거나 확인할 수 없으면 되돌리지 않고 수동 조치로 표시하며, `infra/publish/README.md`의 절차로 복구한다. 이 기능 전에 공개한 세대는 점검 기록이 없어 복원 대상이 아니다. 종료된 장애는 90일 뒤 삭제한다. 로컬 ID/PW 로그인에는 MFA가 없어 복원 승인이 항상 428이다.

상세 페이지의 각 항목은 본문과 버튼을 공유한다. 장애 점검은 게시할 때 확정한 항목 순서에서 첫 항목과 마지막 항목의 주소를 각각 독립된 브라우저로 연다. 항목이 하나면 한 번만 열고, 없으면 상세 주소가 없어 건너뛴다. 재점검할 때도 같은 공개본에서는 같은 주소를 사용한다. 홈과 일반 추가 페이지는 계속 모두 확인한다. 홈 한 개와 추가 페이지 12개 중 한 개가 상세 페이지라면 한 차례에 최대 14개 주소를 연다. 실패 후 재점검과 비교 사이트 점검은 별도다. 중간 항목에만 생기는 화면 오류는 이 표본 점검에서 놓칠 수 있다. 게시·복원 대상에는 전체 항목이 유지된다.

### Operator Cognito login

Use a dedicated Cognito user pool with managed login branding version 2 and support for ACR level 4 and password/TOTP AMR claims, administrator-created users, and required authenticator-app MFA. Disable public registration, other MFA methods, self-service recovery and external identity providers. Create a public app client with the authorization-code grant and the openid scope. Register the exact HTTPS control API callback at /v1/admin/cognito/callback. Studio and the control API need HTTPS origins on the same site for the operations session cookie.

`main`에 병합하기 전에 EC2의 `/etc/grigo/alpha.env`에 `GRIGO_ADMIN_AUTH_MODE=cognito`와 `.env.example`의 풀 ID, 앱 클라이언트 ID, 지정 운영자 `sub`를 설정한다. 외부 제작자 마켓플레이스 심사·중단·신고 처리·이의 결정을 수행하는 운영자는 자기 심사 방지를 위해 `GRIGO_ADMIN_FOUNDER_LINKS`에도 반드시 등록해야 한다(`sub1=founderId1|founderId2,sub2=` 형식; 창업자 계정이 없는 운영자는 `sub=`처럼 등호 오른쪽을 비워 적는다). Cognito 모드에서 `GRIGO_ADMIN_FOUNDER_LINKS`에 없는 운영자 `sub`가 심사·중단·신고 처리·이의 결정을 호출하면 `503 OPERATOR_FOUNDER_LINK_REQUIRED`가 반환된다. Control API 역할에 지정 풀·앱 클라이언트·도메인 조회와 풀 MFA 설정 읽기 권한을 부여한다. 콜백 쿼리 문자열은 접근 로그에서 제외한다. 배포 게이트웨이는 창업자 인증을 OAuth로 실행하므로 기존 ID/PW로 운영자 API에 접근할 수 없다.

자동 배포는 새 릴리스의 `/admin` 응답과 Cognito 로그인 시작 요청의 `307` 및 콜백 주소를 확인한 뒤 nginx 트래픽을 전환한다. 확인에 실패하면 기존 릴리스를 유지한다. 병합 전 격리 환경에서 실제 TOTP 로그인과 `/v1/admin/me`, 긴급 중지 상태 조회를 확인하고, 배포 후 운영 주소에서 다시 확인한다.

For account removal, revoke the approved subject or increment GRIGO_ADMIN_SESSION_GENERATION across the control API before re-enabling access. This invalidates all application sessions. Confirm the affected operator cannot access a protected endpoint with a previously issued cookie. Use the designated administrator for account issuance. For a lost authenticator app, follow the steps below.

#### 운영자 인증 앱 재등록

운영자가 인증 앱을 잃어버리면 지정된 승인자가 직접 만나 본인인지 확인한 뒤 서버에서 초기화한다. 신원 확인 방법은 대면 확인만 허용하며, 승인자는 장애 복원 승인과 별개로 지정한다.

처음 한 번만 준비한다.

1. AWS 관리자가 `bash infra/ec2/aws-operator-audit.sh <인스턴스 ID> <사용자 풀 ID>`를 실행한다. 90일 동안 보관하는 로그 그룹을 만들고 서버 역할에 필요한 권한만 추가한다. 서버 역할은 감사 기록을 쓸 수만 있고 읽거나 지울 수 없다.
2. `/etc/grigo/alpha.env`에 `GRIGO_ADMIN_AUDIT_LOG_GROUP=/grigo/operator-audit`과 `GRIGO_ADMIN_MFA_APPROVER=<승인자 내부 ID>`를 넣고 웹 서비스를 다시 시작한다. 승인자 ID에 이름이나 이메일을 쓰지 않는다. 이때부터 운영자 로그인 결과도 감사 기록에 남는다.

초기화한 뒤에는 **비밀번호만 알면 누구나 새 인증 앱을 등록할 수 있다**. 운영자가 함께 있는 자리에서 실행하고 바로 등록하게 한다. 비밀번호가 다른 사람에게 알려졌을 수 있으면 비밀번호부터 바꾼다.

서버에서 시스템 관리자가 현재 사용 중인 포트(8010 또는 8011)로 실행한다. RDS로 전환한 뒤에는 `alpha.env` 줄 다음에 `--property=EnvironmentFile=/etc/grigo/rds.env \`를 추가한다.

```sh
root="/opt/grigo/${PORT:?set active port}"
systemd-run --pty --wait --collect --uid=ssm-user \
    --property="WorkingDirectory=$root" --property=UMask=0077 \
    --property=EnvironmentFile=/etc/grigo/alpha.env \
    /usr/bin/env "PYTHONPATH=$root" "$root/.venv/bin/python" \
    -m packages.operator_recovery --approver <승인자 내부 ID> --method in-person
```

안내를 읽고 `RESET`을 입력하면 시작 기록, 운영자 로그인 모두 종료, 인증 앱 삭제, Cognito 토큰 무효화, 완료 기록을 차례로 처리한다. 시작 기록을 남기지 못하면 아무것도 바꾸지 않는다. 중간에 멈추면 단계별로 끝난 일과 하지 않은 일을 보여 준다. 원인을 해결하고 같은 명령을 다시 실행해도 된다. 다만 그사이 새로 등록한 인증 앱도 지워진다. 중간에 멈추면 잃어버린 인증 앱으로 들어오지 못하도록 운영자 로그인을 최대 10분 동안 막는다.

실행한 뒤 확인한다.

- 이전에 열어 둔 `/admin` 화면이 로그인을 다시 요구한다.
- 운영자가 `/admin`에서 비밀번호를 입력하고 새 인증 앱을 등록해 로그인한다.
- AWS 관리자가 콘솔의 CloudWatch > 로그 그룹 > `/grigo/operator-audit`에서 명령이 보여 준 요청 번호로 `started`, `finished`, `re-registered`를 확인한다. `re-registered`는 초기화 뒤 처음 성공한 로그인에서 기록하며, 기록하지 못하면 다음 로그인에서 다시 시도한다. 아직 없으면 새 인증 앱 등록이 확인되지 않은 것이다.

감사 기록은 AWS 관리자만 콘솔에서 읽는다. 시각, 결과, 요청 번호, 운영자와 승인자의 내부 ID, 확인 방법, 처리 개수만 남긴다. 이 서버에서 시작하지 않은 로그인 요청은 감사 기록에 남기지 않고 서버 로그에만 남긴다. 실패한 로그인이 한꺼번에 몰리면 일부는 감사 기록 대신 서버 로그에만 `ADMIN_AUDIT result=skipped`로 남는다. 승인자 확인은 이 명령에서만 한다. 서버 역할을 쓸 수 있는 사람은 명령 없이도 인증 앱을 지울 수 있으므로 서버 접근 권한을 승인자와 AWS 관리자로 제한한다.

### 창업자 네이버 로그인 (기본 꺼짐)

Control API에 `GRIGO_ENABLE_NAVER=1`, Studio에 `NEXT_PUBLIC_ENABLE_NAVER=1`을 설정하고 재시작한다. Mock은 `/v1/auth/naver/start`로 A, `?mock_site=founder-b`로 B를 시험한다. 제공자 설정은 실행 프로세스에 적용되므로 방문 고객 로그인을 켜지 않으려면 Runtime과 공유하는 루트 환경에 플래그를 넣지 않는다.

실제 연동은 관리 API의 `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`과 네이버 앱의 콜백 `https://<관리 API 호스트>/v1/auth/naver/callback`이 필요하다. 로그인 후 /me의 내부 userId를 해당 사이트 허용 목록에 추가한다.

## A·B 계정 전환과 공개 전후 확인 (#112)

```powershell
uv run --frozen pytest -q -s tests/test_rehearsal.py
```

임시 SQLite에서 관리 API와 공개 API를 함께 호출한다. 로그인과 AI 응답은 모의로 처리한다. A가 만드는 동안 B로 전환하고, B가 A의 작업을 읽거나 A가 B의 보고서를 읽으면 403이어야 한다. B의 공개 API는 같은 경로에서 V1과 V2를 각각 10번 조회한다. A로 돌아온 뒤에는 채팅 수정과 직접 편집을 구분한다. 정상 출력은 다음과 같다.

```text
M01-05 cross_access=403 visitors=120,144 fixture_clicks=18/52 v1_ok=10 v2_ok=10 session=kept
M06 generated=1 ai_edits=1 manual_edits=2 publication=pending->live
```

직접 눌러 볼 때는 3000·3001·8000·8001 포트가 비어 있는 개발 PC에서 새 PowerShell 창을 연다.

```powershell
$env:GRIGO_DATA = ".local-data/rehearsal-$([guid]::NewGuid())"
$env:GRIGO_STORAGE = 'sqlite'
$env:GRIGO_SPLIT_DB_TEST = '0'
$env:GRIGO_AI_MODE = $env:GRIGO_FOUNDER_AUTH_MODE = $env:GRIGO_AUTH_MODE = 'mock'
$env:GRIGO_SECTIONS = '0'
$env:GRIGO_PUBLIC_ORIGIN = 'http://127.0.0.1:3001'
$env:NEXT_PUBLIC_FOUNDER_AUTH_MODE = 'mock'
$env:NEXT_PUBLIC_CONTROL_API = 'http://127.0.0.1:8000'
$env:NEXT_PUBLIC_RUNTIME_API = 'http://127.0.0.1:8001'
$env:NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN = 'http://127.0.0.1:3001'
npm.cmd run dev
```

1. [Studio](http://127.0.0.1:3000/)에서 Google로 로그인해 A로 한 장짜리 소개 페이지를 요청한다. 별도 브라우저 프로필의 [Studio](http://127.0.0.1:3000/#make)에서 카카오로 로그인하고 B의 **분석**을 연다.
2. B의 방문자 수는 전날 120명, 당일 144명이다. 버튼을 본 52명 중 18명이 누른 값(반올림 35%)은 Studio가 B의 예시 자료에서 가져온다.
3. [B 공개 페이지](http://127.0.0.1:3001/?site=founder-b)에서 방문자로 로그인한다. Studio에서 **개선 시안 보기**만 눌렀을 때는 새로고침해도 기존 제목이다. **V2 적용** 후 같은 주소를 다시 열면 제목만 바뀌고 로그인은 유지돼야 한다.
4. A에서 채팅으로 한 번 고치고 카드를 이동한 뒤 제목을 직접 바꾼다. **공개하기**에서 확인한 후 [A 공개 페이지](http://127.0.0.1:3001/?site=founder-a)에서 제목과 카드 위치를 확인한다. 공개 요청 접수(`202 pending`)와 완료(`live`)는 별도 상태다.

실제 OAuth·모델, 배포 주소의 HTML·CSS·사진과 기존 신청 내역 보존은 별도 배포 시험에서 확인한다.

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

재전송 시에는 같은 키와 본문을 유지한다. 세대 또는 해시가 다르면 409를 반환한다. 복원은 사이트 콘텐츠에만 적용하며 방문 고객 세션은 유지한다. A도 같은 API로 이전 게시를 복원할 수 있다. 복원 후에는 새 기준으로 생성한 초안을 사용한다.

## 합치기 전 점검

- API 모델이나 예제를 바꾸면 `npm.cmd run contracts`로 명세와 요청 예제를 재생성한다. 소비자와 함께 변경하고 PR에서 한 명의 승인을 받는다.
- `npm.cmd run check:contracts`, `npm.cmd test`, `npm.cmd run typecheck`, `npm.cmd run build` 순서로 확인한다.
- 브라우저 시험은 개발 서버를 종료하고 빌드한 뒤 실행한다. 설치된 Edge는 PowerShell에서 `$env:BROWSER_CHANNEL='msedge'`를 설정한다. 기본 Chromium을 쓸 경우 `npx.cmd playwright install chromium`을 한 번 실행한다. 이후 `npm.cmd run e2e`가 독립 DB로 4개 서버를 실행한다.

OpenAI 서버 배포에서는 `GRIGO_OPENAI_SECRET_ARN`을 지정하면 같은 리전의 Secrets Manager JSON에서 `OPENAI_API_KEY`를 읽는다. EC2 역할에는 해당 비밀의 `secretsmanager:GetSecretValue`만 허용한다. 값은 프로세스에 캐시되므로 교체 후 재시작한다. 조회 실패 시 환경변수로 대체하지 않는다. 비밀 ARN 없이 로컬 `OPENAI_API_KEY`를 사용할 수 있다.

### 개인 사이트 목록과 방문 기록 분리 (#105)

```powershell
python -m pytest -q -s tests/test_workspaces.py::test_dashboard_isolation_and_collection_after_restart tests/test_trial_listing.py
```

임시 SQLite에서 시험 계정 2개의 관리 API와 공개 API를 호출하고 새 Python 프로세스에서도 같은 DB를 읽는다. 성공하면 `owners=2 visitors=1,2 collect=off,on cross_access=403 private=404 restart=ok`가 나온다. 내 목록에는 소유한 사이트의 번호와 이름만 나온다.

| 대상 | 확인할 결과 |
| --- | --- |
| 소유자 | 관리 API의 `GET /v1/sites`에서 본인 사이트의 `siteId`와 `name`만 받는다. 이 이름은 초안에서 올 수 있어 방문자 목록에 재사용하지 않는다. |
| 방문자 | 모의 로그인 후 공개 주소에서 한 사이트는 읽지만 공개 API의 `/sites`와 `/hosts` 목록은 404다. 방문자 세션으로 관리 API의 소유자 목록을 요청하면 401이다. |
| 합성 목록 예시 | `trial_only=true entries=1 fields=title,url preview=https://atelier.example.test/`가 나온다. 시험 주소는 실제로 연결되지 않는다. |

`infra/smoke/trial_listing.py`는 서버에 연결하지 않은 검토용 함수다. 예시에서는 별도 목록 동의가 유효하고 소유 계정과 사이트가 존속하며 현재 주소·게시 세대와 승인 내용이 모두 일치할 때만 검토한 제목과 시험 주소를 남긴다. 수집 동의는 목록 동의와 따로 다룬다. 동의 철회·기한 만료, 탈퇴·삭제, 비공개·미게시, 다른 소유자·세대·제목과 초안은 제외한다. 원문 블록, 계정·회원 정보와 방문 지표를 복사하지 않는다.

Snoopykid와 #68·#58·#70 담당자가 동의·철회 기준, 표시 필드와 제목·주소의 개인정보 검토 방법을 합의한 뒤 실제 목록의 필요성을 결정한다. 현재는 타인 목록 화면이나 API를 열지 않는다. 탈퇴와 동의 변경은 시험 데이터로만 재현했다.

별도 시험 환경에서 직접 볼 때는 브라우저 프로필 두 개에 서로 다른 개인 계정으로 로그인한다. 예시 지표를 쓰는 B는 제외한다.

1. 각각 한 사이트를 공개하고, 첫 계정에 공개하지 않은 사이트도 하나 만든다. 두 번째 계정의 목록에는 자기 사이트만 보여야 한다. 공개 뒤 고친 초안 제목은 다시 공개하기 전까지 방문자에게 보이지 않아야 한다.
2. 두 공개 주소를 같은 방문자 브라우저로 연다. 제작자의 사이트 보기 링크는 방문에 포함되지 않으므로 일반 공개 주소를 쓴다. 첫 계정의 분석에서 **방문 기록 그만 모으기**를 누른다.
3. 새 방문자 프로필에서 두 주소를 다시 연다. 첫 사이트는 수집 중지 안내가 나오고, 두 번째 사이트는 방문자가 한 명 늘어야 한다. 첫 사이트의 기존 기록은 남는다. 앞의 자동 시험은 첫 사이트의 방문자 수가 그대로인지도 확인한다.

### A 사이트 공개 내리기와 다시 열기

소유자 인증 후 `/v1/sites/{siteId}` 아래에서 다음 경로를 사용한다. 두 POST는 본문 없이 `Idempotency-Key` 헤더를 보낸다. 같은 동작의 재전송에만 같은 키를 쓰고 새 동작에는 새 키를 쓴다.

| 요청 | 동작 |
|---|---|
| GET /publication | 현재 상태 조회. 최초 게시 전은 `never`, 공개 중은 `live`, 내렸으면 `unpublished`. `?includeRequest=true`로 조회하면 마지막으로 접수한 게시 요청 번호 `latestRequestId`도 반환한다. 요청이 없으면 `null`이며, 번호가 있으면 `GET /releases/{requestId}`로 결과를 재확인한다. |
| POST /unpublish | 진행 중 게시를 `failed` / `PUBLISH_CANCELLED`로 종료하고 마지막 공개본을 숨긴다. 첫 게시 취소 시 `never` 유지 |
| POST /reopen | 내린 시각부터 7일 미만에 마지막 성공본을 그대로 노출한다. 기한 만료·공개본 없음은 409 |

응답 예시 `{"status":"unpublished","reopenUntil":"2027-01-04T00:00:00Z"}`. 나머지 상태에서는 기한이 null이다. 재전송은 이전 응답을 돌려주므로 화면을 복구할 때는 GET으로 다시 조회한다. B의 공개 상태 변경은 403이다.

Runtime의 GET /sites/{siteId}는 내린 동안 503과 `{"errorCode":"SITE_UNPUBLISHED"}`만 반환한다. 이 조합에서만 점검 화면을 표시한다. 최초 공개 전은 404다. 기한이 지나도 계속 숨기며 초안과 이력을 보관한다. 최신 revision과 새 키로 POST /releases가 성공하면 다시 공개된다. 내리기와 다시 열기는 revision과 세대를 바꾸지 않는다.

### 생성 후 확인할 점과 질문 (#52)

실제 모드의 생성은 기존 모델 호출에서 확인할 점도 함께 받는다. 성공 작업의 `notes`는 선택 항목이며 없거나 빈 목록이어도 기존 동작을 유지한다. 수정 작업에는 새 확인할 점과 생성 후 질문을 붙이지 않는다.

기본 API 생성의 출력 여유는 안내를 포함해 8192토큰으로 늘리고, 안내는 중요한 한두 개를 짧게 쓰도록 지시한다. `{"pageType":"none","notes":[]}`처럼 안내 항목이 붙은 비페이지 응답도 `NOT_PAGE_REQUEST`로 처리한다.

```json
{
  "notes": [{"id": "example", "title": "예시 내용을 확인해 주세요", "detail": "실제 안내와 맞는지 확인해 주세요.", "required": true}],
  "questions": [{"id": "place", "label": "장소", "text": "어디에서 이용할 수 있나요?", "type": "text"}]
}
```

확인할 점은 최대 5개다. id는 영문자로 시작하는 서로 다른 식별자이고 title은 120자, detail은 500자 이하의 일반 글자다. HTML·제어 문자는 거절한다. `required: true`는 펼쳐 보이고 나머지는 접어 보여주는 표시 기준이며, 공개를 자동 차단하는 기능은 아니다. 템플릿 이름·처리 시간·모델·결과 파일 이름은 안내에 넣지 않는다.

안내는 기존 `job-meta`에 저장하고 성공 응답을 만들 때만 합친다. 이전 서버가 공유 DB를 읽거나 원복하더라도 작업 본문에는 새 필드가 없어 기존 응답 검증을 유지한다. 공개 페이지의 `spec`이나 초안 내용에는 넣지 않는다. 잘못된 모델 안내는 안내 목록만 버리며, 정상 페이지를 다시 생성하거나 실패시키지 않는다. 페이지 자체의 오류는 기존 출력 재요청과 `INVALID_OUTPUT` 처리를 유지한다. 질문은 기존 규칙대로 최대 3개이며 `asked: true`이면 다시 묻지 않는다. 답변은 기존 수정 API로 합쳐 보내고 2,000자 제한도 유지한다. 사진 질문 활성화와 대화 저장은 추가하지 않는다.
