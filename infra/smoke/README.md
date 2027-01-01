# 정적 공개 전환 관측

컴포넌트 교체 전에는 [제외 섹션 저장 건수와 합성 복원 시험](retired-sections.md)을 확인한다.

`index.html`과 `v2.html`은 합성 시연용 정적 샘플이다. 다음 명령은 대상 URL을 변경하지 않고 HTTP 응답을 CSV에 기록한다.

```sh
python infra/smoke/observe.py https://example.invalid/ --output observation.csv --samples 60
```

기본 1초 간격으로 UTC 시각, HTTP 상태, 응답 시간, `data-version`과 필수 문구 검사 결과를 기록한다. 출력 파일은 덮어쓰므로 실행마다 새 이름을 사용한다. URL에 자격 증명이나 개인정보를 넣지 않는다. 실패 응답이나 잘못된 본문이 있으면 종료 코드가 1이다.

M05는 전환 전부터 같은 URL을 관측하고 V1과 V2 각각 최소 10개 표본을 확보한다. CSV에서 V2 후 V1 재노출과 표본 간격을 별도로 확인한다. 이 도구만으로 필수 정적 자산, 브라우저 화면, 로그인 유지 또는 승인·세대 검사를 검증할 수 없다. 실제 전환과 복원은 게시 담당 경로에서 수행하며 이전 자산과 접수 원장을 보존한다.

로컬 사용 예: `npm run dev:infra`를 실행한 뒤 별도 터미널에서 `python infra/smoke/observe.py http://127.0.0.1:8080/ --output observation.csv --samples 10`을 실행한다. 로컬 결과는 HTTPS·AWS 검증 결과가 아니다.

관리 API와 모의 AI를 중단하고 공개 요청과 게시 재시도를 확인하려면 [F11 로컬 장애 시험](runtime-outage.md)을 따른다.

보관 만료와 동의 철회 후 이전 백업에서 자료가 다시 보이는지 검토하려면
[개인정보 정책 초안과 로컬 모의 시험](privacy-review.md)을 따른다.
