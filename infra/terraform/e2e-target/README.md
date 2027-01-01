# #212 격리 Studio 첫 화면

이 모듈은 승인한 커밋의 실제 Studio 첫 화면과 배포 식별자를 확인한다. 로그인하지 않은 사용자의 `GET /v1/auth/me` 응답만 `200 {}`로 고정한다. 로그인, 계정 저장, AI, 관리자 API, 제작·게시·접수는 시험하지 않는다. `GRIGO_E2E_FADMIN`은 끈다. 운영과 스테이징의 도메인, 로그인 설정, 데이터, 비공개 컴포넌트 원본을 사용하지 않는다.

## 로컬 확인

Node 22와 Python 3.12를 사용한다. 새 체크아웃에서 테스트 의존성 및 Playwright가 사용할 Chrome을 먼저 준비한다. 아래 명령은 저장소 루트 기준이다.

```sh
python -m pytest -q infra/terraform/e2e-target/test_target.py infra/terraform/e2e-target/test_viewer.py
terraform -chdir=infra/terraform/e2e-target fmt -check -recursive
terraform -chdir=infra/terraform/e2e-target init -backend=false
terraform -chdir=infra/terraform/e2e-target validate
terraform -chdir=infra/terraform/e2e-target test
```

Terraform 시험은 1.7 이상에서 가짜 공급자와 계획만 사용한다. 초기화에는 고정한 공급자 설치가 필요하다. 아래 예시의 주소는 로컬 빌드에 넣을 가상 값이다. 브라우저에서 이 주소를 직접 열지 않는다.

```powershell
$sha = git rev-parse HEAD
python -I infra/terraform/e2e-target/prepare.py --sha $sha --origin https://dexampleonly1.cloudfront.net --offline
node infra/terraform/e2e-target/preview.mjs $sha
```

- `--offline`은 npm 캐시가 있을 때 쓴다. `prepare.py`가 해당 Git 커밋의 Studio와 의존 소스만 임시 폴더에 풀고 새로 빌드한다. 기존 빌드나 로컬 설정을 가져오지 않는다. 같은 SHA의 검토 폴더를 덮어쓰지 않는다. 다른 대상은 새 체크아웃에서 준비한다.
- `preview.mjs`는 오프라인 Chrome의 요청에 로컬 파일로 응답한다. 두 화면에서 `guest OK`와 `unexpected requests and errors 0`을 확인한다. `.review/<SHA>/preview-1280.png`와 `preview-360.png`를 열면 로그인 버튼과 제작 요청란이 보인다. 로그인 전 요청란은 읽기 전용이다. 외부 글꼴을 차단해 시스템 글꼴로 표시될 수 있다.
- `.review/<SHA>/manifest.json`의 파일과 해시를 확인한다. 홈페이지가 참조한 JS·CSS·아이콘, 채팅 아이콘, `release.txt`, 익명 응답만 포함한다. 소스맵, 관리자, 컴포넌트 원본, 환경 파일, 사진, 사전 생성된 다른 페이지를 올리지 않는다. 자동 검사는 일부 노출 징후를 찾으므로 검토자가 새 의존성과 민감 정보 유무를 함께 확인한다. 화면 캡처도 업로드 대상에서 제외한다.

## 승인 후 담당자가 준비할 순서

1. **Snoopykid**가 별도 상태 저장 위치, 격리할 계정과 비용, 승인 커밋, 회수 일정을 확인한다. 이 모듈에는 OIDC·CodeBuild·IAM 역할이나 DNS 설정이 없다. GitHub 환경 보호와 실행 권한은 [실행 모듈](../e2e/README.md)에서 따로 관리한다.
2. 아래 발급 절차로 준비한 `account_id`와 전용 `viewer_public_key_pem`만 주고 첫 계획을 검토한다. 이 단계의 배포는 비활성 상태이며 객체가 없다. 최초 승인 적용 후 `target_origin`, `viewer_key_id`, `expires_at`을 확인한다. 공개키만 입력한다. 개인키와 쿠키는 Terraform, 저장소, 배포 산출물, 출력에 넣지 않는다.
3. 깨끗한 별도 체크아웃에서 위 빌드 명령의 `--origin`에 **실제 target_origin**을 사용한다. `prepare.py`의 같은 명령에 `--check`를 추가해 다시 검사한다. 표기된 `release_sha`, `manifest_sha256`을 각각 검토한 값으로 지정한다. 최초 계획과 동일한 상태를 유지한다. 아티팩트의 호스트와 SHA가 실제 대상에 맞고 모든 바이트와 인라인 스크립트 해시가 검토본과 일치해야 한다. 계획과 상태 파일에는 선별한 정적 파일이 담기므로 비공개로 관리한다.
4. **Snoopykid**가 두 번째 계획과 공개 범위를 승인한 후에만 게시한다. 모든 파일을 올린 뒤 별도 실행 주체가 짧은 만료의 [CloudFront 서명 쿠키](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-signed-cookies.html)를 발급한다. 사용자 지정 정책의 리소스는 해당 `target_origin` 아래의 `/*`로 한정한다. 만료는 `expires_at`을 넘지 않는다. `CloudFront-Policy`, `CloudFront-Signature`, `CloudFront-Key-Pair-Id`, `CloudFront-Hash-Algorithm=SHA256`을 호스트 전용 쿠키로 설정한다. 경로는 `/`이며 Secure·HttpOnly로 제한한다. 브라우저와 별도 HTTP 요청 컨텍스트 모두 필요하다. 서명 URL, 전역 인증 헤더, 공개 로그에 전달하지 않는다.
5. **실행 담당자**가 무서명·만료 쿠키, 다른 SHA, 허용되지 않은 경로, 코드빌드 취소가 차단되는지 확인한다. 올바른 서명에서만 첫 화면과 `/release.txt` 첫 필드의 전체 SHA를 확인한다. 서명 검증은 신뢰 키 그룹을 설정한 CloudFront가 담당한다. 로컬 시험은 쿠키 누락과 경로 조건을 재현하며 실제 서명·배포·요금을 확인하지 않는다.

## 검토자 전용 서명 발급

Terraform 상태와 AWS 자격 증명은 승인된 사용자만 접근하는 전용 작업 폴더에 둔다. GitHub에 올리지 않는다. Node 22와 boto3가 설치된 Python 3.12가 필요하다.

1. 첫 터미널에서 이 모듈로 이동하고 AWS 프로필과 계정을 대조한 후 `python -I issue_viewer.py --account <대상 계정>`을 실행한다. 모듈의 `.review/viewer.pem`에는 공개키만 기록된다. 개인키는 Node 프로세스의 메모리에만 존재하고 종료 시 복구할 수 없다.
2. 두 번째 터미널에서 공개키 파일 전체를 `TF_VAR_viewer_public_key_pem`으로 읽는다. 앞 절의 초기 계획과 준비한 파일의 계획을 분리해서 검토한다. 초기 계획에는 버킷 정책도 객체도 없다. 두 번째 계획의 버킷 정책은 실제 ARN으로 IAM Access Analyzer를 통과한 뒤에만 적용한다.
3. CloudFront의 배포가 완료된 후 첫 터미널에 `ISSUE`를 입력한다. 계정·배포 주소·버전·신뢰 키를 확인한 뒤 고정 만료 1분 전까지 유효한 서명 쿠키 네 개만 표준 Parameter Store SecureString에 저장한다. 매개변수 이름은 `/grigo/e2e/viewer/<배포 주소의 첫 레이블>`이다. 기존 값을 덮어쓰지 않는다. 발급과 재시도 시 만료까지 10분 넘게 남아 있어야 한다.
4. 수동 실행 전 CodeBuild 서비스 역할의 정확한 매개변수 권한을 확인한다. 실제 값과 요청 헤더는 로그, 테스트 보고서, 티켓, 브라우저 주소에 남기지 않는다. 실행 이후에는 해당 매개변수를 명시적으로 지우고 배포 리소스를 회수한다. 시간 제한은 접근을 막지만 리소스를 제거하지는 않는다.

### 발급을 다시 시도할 때

- 첫 터미널을 유지한다. 배포·키 그룹의 전파를 기다리거나 Terraform 상태 접근을 복구한다. SSO 만료 시 다른 터미널에서 같은 프로필로 다시 로그인한다. 현재 터미널에서 `ISSUE`를 다시 입력하면 계정과 배포를 재확인한다. 서명 전에는 같은 개인키가 유지된다.
- SSM 응답을 받지 못한 경우 **Snoopykid**가 서울 리전에서 정확한 매개변수의 존재 여부·유형·버전·수정 시각을 값 조회 없이 확인한다. 없을 때만 `ISSUE`를 다시 입력한다. 서명 이후에는 메모리에 보관한 동일한 쿠키만 같은 배포 ID·주소·공개키·커밋·만료에 대해 재사용한다. 대상이 바뀌면 저장을 거부한다.
- 매개변수가 이미 있으면 발급 성공으로 간주하지 않는다. [덮어쓰기 없는 생성 요청](https://docs.aws.amazon.com/systems-manager/latest/APIReference/API_PutParameter.html)을 유지하며, 승인된 전용 실행으로 기존 서명의 유효성을 확인한다. 다른 작업의 매개변수나 출처가 불확실한 값은 변경하지 않는다. `STOP`을 입력하면 메모리의 키와 서명이 사라진다.

### 터미널이 닫혔거나 서명 자체가 실패할 때

1. **Snoopykid**가 해당 발급 프로세스가 끝났고 같은 대상의 배포와 시험이 중지됐는지 확인한다. 기존 매개변수가 유효하다면 남은 기간에 사용한다. 재발급이 필요하다면 기존 값을 사용하는 작업이 없는지 확인하고 해당 매개변수의 회수 승인을 별도로 받는다.
2. 전용 작업 폴더에서 기존 공개키만 아래와 같이 보관한다. 기존 Terraform 상태, 검토한 빌드와 매니페스트를 보존한다. 기존 `.review/viewer.pem`을 자동으로 교체하지 않는다.

   ```powershell
   Rename-Item -LiteralPath .review/viewer.pem -NewName "viewer-$([guid]::NewGuid()).pem" -ErrorAction Stop
   python -I issue_viewer.py --account (Read-Host '승인한 시험 계정 번호')
   ```

3. 두 번째 터미널에서 `$env:TF_VAR_viewer_public_key_pem = Get-Content -Raw -LiteralPath .review/viewer.pem`으로 새 공개키를 읽는다. 같은 상태와 기존의 승인된 입력값으로 전체 계획을 검토한다. 공개키 이름에는 줄바꿈을 정규화한 PEM의 SHA-256 앞 32자가 들어간다. 이전 고정 이름을 사용하던 대상도 새 키로 교체 계획을 검토한다.
4. [새 공개키 생성 후 기존 키 삭제](https://developer.hashicorp.com/terraform/language/meta-arguments/lifecycle#create_before_destroy) 순서와 그 사이의 기존 키 그룹 갱신을 확인한다. 배포·버킷·주소·빌드·만료 기준의 교체나 변경이 있으면 멈춘다. 기존 키만 먼저 삭제하거나 키 그룹의 서명 요구를 해제하지 않는다. [기존 키가 사용 중](https://docs.aws.amazon.com/cloudfront/latest/APIReference/API_DeletePublicKey.html)이면 그룹의 참조와 전파 상태를 확인하고 같은 키와 상태로 계획을 다시 검토한다.
5. 별도 승인 후 키 교체와 전파가 끝나면 기존 매개변수의 회수 여부를 확인하고 새 터미널에서 `ISSUE`를 입력한다. 만료가 임박했으면 해당 대상을 회수한다. 로컬 시험은 공개키 이름·교체 설정과 재시도를 검사한다. 실제 변경 순서, 전파와 서명 검증은 승인된 격리 환경에서 확인해야 한다.

## 격리와 회수

- S3 공개 접근을 모두 차단한다. [OAC](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html)가 HTTPS로 서명하는 S3 REST 원점을 쓰며 배포 ARN과 검토된 경로로 읽기 범위를 제한한다. 외부 열람은 별도로 신뢰 키 그룹과 경로 검사에서 제한한다. 적용 전에는 권한을 가진 계정 내부의 기존 IAM 접근도 검토한다.
- 기본 CloudFront 주소만 사용한다. 하나의 HTTPS 동작에서 GET과 HEAD, 승인한 경로만 허용한다. [캐시를 끄고](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-cache-policies.html) `no-store`로 응답한다. 외부 폰트·API·폼 전송은 CSP로 차단한다. 로컬 화면이 보여도 OAuth나 실 API의 정상 동작을 의미하지 않는다.
- 최초 생성 후 168시간이 지나면 CloudFront 함수와 S3 정책 모두 차단한다. 재게시해도 만료 시각은 연장되지 않는다. S3 객체는 생성 후 7일 수명 규칙을 적용한다. [삭제는 지연될 수 있다](https://docs.aws.amazon.com/AmazonS3/latest/userguide/lifecycle-expire-general-considerations.html). 만료가 인프라 삭제를 대신하지 않는다.
- **Snoopykid**가 시험 직후 서명 발급을 중지하고 배포와 전용 리소스의 철거 계획을 따로 검토한다. 저장소 강제 비우기는 사용하지 않는다. 작은 규모라도 S3 저장·요청, CloudFront 요청·전송·함수, 별도 CodeBuild 실행 비용을 기록한다. 캐시가 없으므로 반복 조회도 원점 요청에 포함한다.
