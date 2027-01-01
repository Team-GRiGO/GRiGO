<p align="center">
  <img src="docs/design/logo_black.svg" alt="GRiGO" width="260">
</p>

<p align="center">말로 만들고, 바로 고치고, 반응을 보며 키우는 웹사이트 빌더</p>

<p align="center">
  <a href="https://grigo.site">서비스 바로가기</a> ·
  <a href="#내-컴퓨터에서-실행하기">내 컴퓨터에서 실행하기</a> ·
  <a href="docs/development.md">개발 안내</a>
</p>

## GRiGO란

GRiGO는 코드를 몰라도 웹사이트를 만들고 운영할 수 있게 돕는 서비스입니다. 만들고 싶은 사이트를 평소 말하듯 설명하면 AI가 초안을 만듭니다. 화면을 보며 고치고 공개한 뒤에는 방문자가 어디까지 봤는지 확인하고 다음에 고칠 점을 찾습니다. 업종을 가리지 않고 쓸 수 있는 서비스를 목표로 합니다.

## 무엇을 할 수 있나요

| 기능 | 설명 |
|---|---|
| **말로 만들기** | 원하는 사이트를 설명하면 초안을 만듭니다. 정보가 부족하면 먼저 물어보고, 사진이나 글을 참고 자료로 첨부할 수 있습니다 |
| **AI로 고치기** | "제목을 더 짧게"처럼 요청하면 그 부분을 바꿉니다 |
| **직접 고치기** | 화면에서 글과 순서를 직접 바꿉니다. 바꾼 내용은 자동으로 저장됩니다 |
| **공개하기** | 확인한 버전만 공개합니다. 공개를 내려도 7일 안에는 바로 다시 열 수 있습니다 |
| **반응 보기** | 하루 방문자 수, 구간별로 본 사람, 버튼을 누른 사람을 보여줍니다 |

### 준비 중인 기능

- 여러 페이지로 된 사이트
- 신청, 예약, 주문과 결제
- 모든 사이트에서 받는 AI 개선 제안. 지금은 예시 사이트에서만 볼 수 있습니다

## 사용법

1. [grigo.site](https://grigo.site)에서 Google 또는 카카오로 로그인합니다.
2. 만들고 싶은 사이트를 입력합니다. 어떤 곳인지, 누가 보는지, 방문자가 무엇을 하길 바라는지 적으면 결과가 좋아집니다.
3. 초안을 보며 채팅으로 요청하거나 화면에서 직접 고칩니다.
4. **공개하기**를 누르고 내용을 확인하면 주소가 생깁니다.
5. 분석 화면에서 방문자 반응을 보고 다시 고칩니다.

이렇게 요청해 보세요.

> 동네 빵집을 소개하는 페이지를 만들어줘. 대표 메뉴 세 가지와 영업시간, 찾아오는 길이 보이면 좋겠어.

> 1인 인테리어 사무소 페이지가 필요해. 작업 방식과 상담 순서를 차분한 느낌으로 보여줘.

로그인한 계정마다 사이트를 하나 만들 수 있습니다. 첫 초안은 본인만 볼 수 있고, 공개하기 전에는 주소를 열어도 보이지 않습니다.

## 내 컴퓨터에서 실행하기

[Node.js 22](https://nodejs.org)(22.14 이상), [Python 3.12](https://www.python.org/downloads/), [uv](https://docs.astral.sh/uv/getting-started/installation/)가 필요합니다. AWS 계정이나 소셜 로그인 키는 없어도 됩니다.

**1. 내려받기**

[ZIP으로 받아](https://github.com/Team-GRiGO/GRiGO/archive/refs/heads/main.zip) 압축을 풀거나 Git으로 받습니다.

```bash
git clone https://github.com/Team-GRiGO/GRiGO.git
cd GRiGO
```

**2. 설치하고 실행하기**

```bash
npm ci
npm run setup
npm run dev
```

Windows PowerShell에서 `npm` 실행이 막히면 `npm.cmd`를 씁니다.

**3. 열어 보기**

브라우저에서 <http://127.0.0.1:3000>을 열고 Google로 로그인합니다. 실제 계정이 아닌 시험용 계정으로 바로 들어갑니다. 끝낼 때는 터미널에서 `Ctrl+C`를 누릅니다.

처음에는 AI를 부르지 않습니다. 입력한 문장이 제목에 들어가고 나머지는 **정해진 예시 내용**으로 채워집니다. 요청대로 만들려면 `.env.example`을 `.env`로 복사하고 아래 두 값을 넣은 뒤 다시 실행합니다. OpenAI 사용 요금이 발생하며, 키는 Git에 올리지 마세요.

```dotenv
GRIGO_AI_MODE=openai
OPENAI_API_KEY=발급받은_키
```

## 개발에 참여하기

구조, API, 시험 방법은 [개발 안내](docs/development.md)에, 화면 규칙은 [디자인 가이드](DESIGN.md)에 있습니다. 오류나 제안은 [이슈](https://github.com/Team-GRiGO/GRiGO/issues)에 남겨 주세요.

## 라이선스

[Apache License 2.0](LICENSE)
