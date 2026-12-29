# grigo.site DNS 전환

기존 EC2/RDS 상태와 분리된 작업 디렉터리. 기존 CloudFront와 ACM은 조회 결과만 대조하며 이 모듈에서 import하지 않는다. Terraform 1.6 이상, AWS CLI v2, PowerShell 7 사용.

1. 가비아 전체 표를 local/에만 보관한다. 레코드 키는 상대 호스트와 타입(예: api CNAME), 값은 ttl과 values 배열이다. 동일 호스트·타입은 한 배열에 합친다. MX 우선순위와 SRV 우선순위/가중치/포트를 포함한다. 루트 SOA·NS는 AWS가 발급한다. 기존 루트 A/AAAA, DNSSEC DS, 포워딩, 와일드카드 및 중복 호스팅 영역 유무를 별도 확인한다. TTL 변경은 기존 TTL이 지난 뒤 효력이 생긴다.
2. terraform.tfvars.example을 terraform.tfvars로 복사한다. 계정 ID와 CloudFront의 IPv6 활성화 여부를 확인하고 전체 레코드를 채운 뒤 inventory_confirmed를 true로 바꾼다. API CNAME은 배포의 실제 도메인과 일치해야 한다. 인증용 CNAME은 ACM의 현재 두 도메인과 대조한다. 원본 CNAME은 가비아 값 그대로 이관한다.
3. terraform init -lockfile=readonly 후 terraform plan -out=dns.tfplan 실행. 공개 영역 1개, 기존 레코드 세트 N개, 별칭 A 1개 및 IPv6 사용 시 AAAA 1개만 추가되는지 확인한다. 변경·삭제 발생 시 중단한다. 비용과 기존 영역 중복을 확인한 후 terraform apply dns.tfplan 실행. 상태 파일은 보안 백업하고 생성된 네임서버 네 개를 확인한다.
4. 각 신규 권한 서버에 Resolve-DnsName -Server 서버 -Name grigo.site -Type A -DnsOnly 등으로 모든 레코드를 직접 조회한다. 루트 HTTPS와 api, 공개본 및 실제 OAuth를 확인한다. DNSSEC DS가 활성화된 경우 서명 전환 계획을 먼저 확정한다.
5. 가비아 도메인 관리에서 네임서버를 새 네 개로 교체한다. 기존 DNS 영역과 인증 레코드는 최소 48시간 및 이전 위임 TTL 경과까지 유지한다. 장애 시 이전 네임서버 세트로 복원하고 양쪽 응답을 검사한다. 위임 중인 영역 삭제 금지.
