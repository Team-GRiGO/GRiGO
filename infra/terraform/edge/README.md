# 서울 ECR과 ECS 등록 기록

2026-12-29 · #49, #106 진행 상황. 배포 경로를 재현하고 DNS 전환과 태스크 등록을 구분하기 위해 기록한다.

## 확인 결과

- #49에서 요청한 https://api.grigo.site/ 와 https://grigo.site/ 모두 HTTPS GET 200을 반환했다. 응답 코드만으로 로그인, Bedrock 호출, 실제 서비스 버전은 확인할 수 없다.
- #106 공개 NS 조회 결과는 Terraform의 Route 53 권한 서버 네 곳과 일치했다. 각 서버에서 기존 CNAME 4건이 DNS 상태와 일치하고 루트 A·AAAA 응답이 있었다. 이전 NS 백업과 가비아 원본 대조 증빙은 별도로 확인해야 한다. [DNS 복구 절차](../dns/README.md)를 따른다.
- 사용자 실행 결과로 control과 runtime의 ECR push 및 ECS 등록 후 digest 대조가 성공했다. 로컬 edge 상태 23개 중 IAM 역할·인라인 정책·태스크 정의가 각각 2개다. 실행 중인 서비스와 ALB는 이 상태에 없다. #89의 10계정 시험과 #83의 승인 번들 검증은 별도다.

## 재현과 복구

저장소 루트를 빌드 컨텍스트로 사용하고 이 디렉터리의 Dockerfile에서 control과 runtime을 각각 선택한다. 두 저장소에 같은 새 태그를 사용한다. Windows 자격 증명 저장 오류는 임시 Docker 설정으로 우회했고 push 후 삭제했다.

Terraform은 기존 edge 상태에서 실행한다. 두 저장소에서 같은 태그의 digest를 조회해 smoke_digests에 control과 runtime을 함께 지정한다. 검증식에서 키 목록과 튜플 비교가 실패해 양쪽을 리스트로 통일했다. 빈 맵과 기존 digest 형식은 유지한다. 등록 후 입력을 제거하면 다음 계획에서 관련 리소스 삭제가 제안될 수 있다. 이전 버전 복구 시 두 이전 digest를 함께 지정하고 교체 계획을 검토한다.

Terraform 1.17.3에서 비교식 수정 전 false, 수정 후 true를 확인했다. dns와 edge의 fmt 및 validate를 통과했다. 실제 태스크 실행과 서비스 전환은 별도 단계다.
