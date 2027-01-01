# 같은 커밋의 Studio·방문자 화면과 API 확인

이 절차는 #269의 후보 주소 `https://staging.grigo.site`에만 적용한다.
이 코드로 DNS, AWS 리소스, 비밀값이나 로그인 제공자 설정이 바뀌지 않는다.
운영 `grigo.site`와 기존 EC2 배포 스크립트는 그대로 사용한다.

## 로컬에서 먼저 확인

```sh
python -m pytest -q tests/test_https_gateway.py tests/test_founder_auth.py tests/test_student_oauth.py
```

테스트는 임시 데이터와 가짜 비밀값 응답을 사용하며 OAuth 제공자와의 코드 교환을 대체한다.
브라우저에서 쓸 수 있는 모의 로그인이나 비밀번호는 열지 않는다.
두 역할의 세션 유지·로그아웃, 이전 api 주소에서 로그인 시작, 잘못된 출처의 쓰기 거부,
허용된 공개 사이트의 신청 요청, 서로 다른 커밋의 화면 거부를 확인한다.

## 검토 후에만 준비할 환경

1. 인프라 담당 Snoopykid가 이름 충돌과 인증서 범위, 격리 계정이나 역할, 별도 저장소와
   게시 목적지, 비용 한도 및 회수 시점을 확인한다. 운영 `alpha.env`, 운영 DB,
   기존 게시 스택과 자격 증명을 재사용하지 않는다. 코드의 주소·커밋 검사는
   실제 데이터와 권한이 격리됐음을 보장하지 않는다.
2. 승인한 전체 커밋의 깨끗한 Git 체크아웃에서 기존 컴포넌트 설치 절차를 거쳐
   아래 환경으로 빌드한다. 두 변수는 API 시작 때도 같아야 한다.
   빌드 전, 빌드 후와 게이트웨이 시작 시 Git을 사용할 수 있어야 한다.
   운영의 tar 배포 경로에는 이 조건이 적용되지 않는다.

   ```sh
   export GRIGO_CONTROL_ORIGIN=https://staging.grigo.site
   export GRIGO_STAGE_SHA="${APPROVED_SHA:?승인한 전체 SHA를 먼저 설정하세요}"
   bash infra/ec2/build.sh
   ```

3. 기존 게이트웨이 `infra.ec2.gateway:create_app`과 같은 체크아웃을 사용한다.
   별도의 `GRIGO_FORMS_API_ORIGIN`을 설정한다면 위 주소와 같아야 한다.
   프록시는 검증된 Host만 전달하고 쿠키·쿼리·Origin·OPTIONS를 유지한다.
   로그인과 API 응답은 공유 캐시에 저장하지 않는다. 다른 Host는 421로 거절한다.
4. 로그인 담당자는 별도 승인 후 Google과 카카오의 두 콜백을 확인한다.
   제작자는 `/v1/auth/{google|kakao}/callback`, 방문자는 `/auth/{google|kakao}/callback`이다.
   기존 운영 등록은 유지한다. #201의 네이버 활성화는 보류하고 빌드와 서버 모두 끈다.

## 직접 확인

- 첫 화면과 `/?site=founder-b` 아래쪽의 **스테이징 · 커밋 앞 8자리**를 누른다.
  새 탭에 승인한 전체 커밋과 `staging`이 나온다. `/class/release.txt`도 같아야 한다.
  개발자 도구의 네트워크에서 `/v1/auth/me`와 `/auth/me`의 `X-GRiGO-Revision`도
  동일하고 `X-GRiGO-Environment`가 `staging`인지 확인한다.
- 제작자와 방문자 각각 Google·카카오로 로그인하고 같은 호스트의 첫 화면 또는
  기존 방문자 사이트로 돌아오는지 확인한다. 새로고침 후 이름이 유지되고 한 역할에서
  로그아웃해도 다른 역할의 세션은 유지돼야 한다. 운영 #110에서는 이전
  `api.grigo.site` 링크도 `grigo.site`로 돌아와야 한다.
- Studio·API 담당자는 시험 계정 두 개로 제작·공개·신청·신청 내역 확인을 반복한다.
  상대 계정의 초안과 접수 내역에 접근할 수 없어야 한다. 가상 정보만 사용한다.
- 검토를 마치면 Snoopykid가 시험 트래픽을 차단하고 시험 세션, 데이터, 게시 파일,
  임시 권한과 주소를 회수한다. 운영 전환은 사용자 확인 뒤 별도 결정한다.
