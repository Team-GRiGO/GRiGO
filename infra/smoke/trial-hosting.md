# #108 D1 · 전용 환경 연습

Snoopykid가 주소와 승인·회수 흐름을, JSZeroDev가 Studio에서 보이는 결과를 확인한다. #124·#60 담당 gmhan99-collab과 연결할 서버 및 DB 작업은 합성 데이터로만 재현한다. 월 12,000원은 모든 선택에 공통인 가상의 시험 금액이다. 실제 요금이나 가격 정책은 정해지지 않았다.

## 직접 확인하기

기존 로컬 실행 절차에서 두 서버를 루프백에만 열고 Studio는 `http://127.0.0.1:3000`에서 연다. 실제 OAuth·모델·분리 DB·외부 게시 설정에서는 시험을 켤 수 없다.

- API 시작 전에 `GRIGO_TRIAL_HOSTING=1`, `GRIGO_ROLE=all`, `GRIGO_AI_MODE=mock`, `GRIGO_AUTH_MODE=mock`, `GRIGO_FOUNDER_AUTH_MODE=mock`, `GRIGO_STORAGE=sqlite`와 새로운 시험 전용 `GRIGO_DATA` 폴더를 설정한다.
- Studio 시작 전에 `NEXT_PUBLIC_TRIAL_HOSTING=1`, `NEXT_PUBLIC_AUTH_MODE=mock`, `NEXT_PUBLIC_FOUNDER_AUTH_MODE=mock`, `NEXT_PUBLIC_OFFLINE=0`, `NEXT_PUBLIC_CONTROL_API=http://127.0.0.1:8000`을 설정한다.

1. 모의 Google 계정으로 로그인해 프로필의 **계정 → 전용 환경 연습**을 연다. 공용, 월 0원, 누적 0세트가 보인다.
2. **신청 받기**와 `atelier`를 선택하고 **시험 비용 확인**을 누른다. 월 12,000원과 `atelier.hosting.test`가 보이며 아직 서버가 없다. 주소와 금액을 확인하기 전에는 승인할 수 없다.
3. 확인란과 **같은 승인 요청을 3번 보내 보기**를 선택하고 **시험 승인하기**를 누른다. 누적 1세트가 표시된다. **시험 주소 연결 확인**으로 서버와 기능이 일치하는지 보고 서버 번호와 자료 번호를 적어 둔다. `.hosting.test`는 소유자 화면에서만 확인하는 가상 주소다.
4. 다른 브라우저의 모의 카카오 계정으로 같은 이름을 시도한다. 중복 안내가 보인다. **예약 받기**와 `workshop`을 사용해 승인하면 별도의 서버와 자료 번호가 보인다.
5. Google 계정에서 **연습 공개 내리기**를 누른다. 주소 연결은 즉시 꺼지며 유예 중에는 서버와 자료 접근, 시험 금액을 유지한다. **6일 경과 → 공개 재개** 후 서버와 자료 번호가 같고 누적 1세트다.
6. 다시 내린 뒤 **7일 경과**를 누른다. 시험 비용은 0원, 서버는 회수, 자료 접근은 중지된다. 주소와 자료 번호는 유지되며 카카오 계정의 환경은 그대로다.
7. **재개 비용 확인 → 다시 승인하기**로 새 서버에 같은 주소와 자료가 연결된다. 누적은 2세트, 현재 서버는 1개다. 7일은 공개를 내린 순간부터 센다. 유료 이용 만료일과 실제 결제를 다루지 않는다.

## 소유자 전용 시험 API

기본 경로는 `/v1/sites/{siteId}/trial-hosting`이다. 모의 로그인 쿠키를 쓰며 개발용 토큰만으로 접근할 수 없다. 별도 도메인 신청, 실제 공개본과 주소, 공개 API 명세는 변경하지 않는다.

| 요청 | 입력과 결과 |
| --- | --- |
| GET 기본 경로 | `state`는 `shared`, `active`, `paused`, `reclaimed` 중 하나다. 상태에는 `version`, `now`, `host`, `feature`, `monthlyCost`, `currency`, `serverId`, `dbRole`, `dbAccess`, `dataId`, `provisionCount`, `reclaimAt`, `quote`가 있다. |
| POST `/quotes` | `{version, slug, feature}`로 공용 상태에서 견적을 받는다. `feature`는 `forms` 또는 `booking`이다. 주소 이름은 영문·숫자와 중간 붙임표 1~63자로 기존 예약어와 `xn--` 접두어를 제외한다. 견적은 주소를 선점하지 않는다. |
| POST `/{requestId}/approve` | 견적의 `requestId`를 `Idempotency-Key`에도 넣는다. `{approved:true, ownerConfirmed:true, slug, feature, monthlyCost}`가 견적과 일치해야 주소와 환경이 함께 연결된다. 같은 요청 재전송은 현 상태만 돌려주며 회수한 서버를 다시 켜지 않는다. |
| POST `/unpublish` | `{version}`으로 주소 연결을 끄고 회수를 예약한다. |
| POST `/advance` | `{version, days}`로 해당 사이트의 시계만 1~31일 이동한다. 시각은 2030-01-01 00:00 UTC부터 센 Unix 초다. 견적은 600초, 유예는 604800초에 끝난다. 실제 시간은 흐름에 영향을 주지 않는다. |
| POST `/resume` | `{version}`으로 유예 중 회수를 취소하거나, 회수 후 같은 주소와 기능의 재승인용 견적을 받는다. |
| GET `/route?host=atelier.hosting.test` | 현재 사이트에 연결된 활성 주소에서만 `{host,serverId,feature}`를 반환한다. 나머지는 404다. 외부 주소를 조회하지 않는다. |

상태를 바꾸는 요청은 최신 상태를 반환한다. 버전 충돌(`STATE_CHANGED`)은 다시 조회한다. 주소 충돌(`HOST_TAKEN`)은 다른 주소로, 견적 변경·만료(`QUOTE_CHANGED`, `QUOTE_EXPIRED`)는 공용일 때 `/quotes`, 회수 후에는 `/resume`으로 다시 확인한다. 잘못된 이름이나 승인 누락은 422로 거절한다.

## 재현과 종료

```sh
uv run --frozen python -m pytest -q tests/test_trial_hosting.py tests/test_trial_domains.py tests/test_ec2_bundle.py
npx vitest run apps/studio/app/trial-hosting.test.tsx
```

API 시험은 동일 승인 동시 3회, 두 소유자의 주소 경쟁, 생성 도중 실패와 재시도, 회수 전후의 자료 보존을 확인한다. 서버·DB 역할은 시험 원장의 식별자로만 표현한다. 실제 접근 권한이나 DNS 연결을 검증하려면 별도의 승인이 필요하다. 원장은 `GRIGO_DATA/trial-hosting.sqlite`에 저장한다. 초기화는 새 시험 폴더로 하고 종료할 때 두 플래그를 해제해 로컬 서비스를 다시 시작한다.
