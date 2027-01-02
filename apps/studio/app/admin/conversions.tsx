import { localTime } from "./operations";
import styles from "./page.module.css";
import { Card, Grid, Kpi, More, NoData, Note, Pair, Pill } from "./ui";
import { LandingCard, LandingKpi, useTraffic } from "./traffic";
import { count, isBefore, periodQuery, PeriodView, type PeriodProps } from "./usage";

// none은 분모가 0, observing은 아직 바뀔 수 있는 잠정값이다.
type Rate = { rate: number | null; status: "none" | "observing" | "final" };
type Conversions = {
  asOf: string;
  recording: boolean;
  // 기록한 적이 없으면 null
  since: string | null;
  start: string;
  end: string;
  login: Rate & { started: number; succeeded: number; pending: number };
  firstGenerationAccepted: Rate & { accounts: number; accepted: number; observing: number; expired: number; unknown: number };
};

const percent = ({ rate }: Rate) =>
  rate === null ? "산출 불가" : rate.toLocaleString("ko-KR", { style: "percent", maximumFractionDigits: 1 });

function RateSub({ status, children }: { status: Rate["status"]; children: string }) {
  return <><span>{children}</span>{status === "observing" && <Pill kind="run">집계 중</Pill>}</>;
}

function ConversionDetail({ found, period, onAccessError }: { found: Conversions } & Pick<PeriodProps, "period" | "onAccessError">) {
  const traffic = useTraffic(periodQuery(period), onAccessError);
  const { since, recording } = found;
  // 기간이 모두 집계 시작 전이면 0건이 아니라 수집 전이다.
  const collected = since !== null && isBefore(since, found.end);
  const login = collected ? found.login : null;
  const generation = collected ? found.firstGenerationAccepted : null;
  const people = (value?: number) => value === undefined ? <NoData /> : count(value);
  return (
    <>
      {!recording && (
        <p className={styles.notice}>
          {since === null ? "서버에서 기록을 꺼 두어 로그인과 첫 생성을 모은 적이 없어요."
            : "지금은 서버에서 기록을 꺼 두었어요. 꺼져 있는 동안의 로그인과 첫 생성은 수치에 없고, 끄기 전에 시작한 로그인은 끝났어도 미완료로 보일 수 있어요."}
        </p>
      )}
      {since !== null && isBefore(found.start, since) && (
        <p className={styles.notice}>
          {localTime(since)} KST부터 집계했어요. {collected ? "그 전은 수집 전이라 수치에 없어요." : "그 전 기간의 로그인과 첫 생성은 알 수 없어요."}
        </p>
      )}
      <Grid columns="4">
        <LandingKpi found={traffic} />
        <Kpi icon="login" label="로그인 시작" value={login && count(login.started)} unit="회"
          sub={login ? `성공 ${count(login.succeeded)} · 진행 중 ${count(login.pending)} · 미완료 ${count(login.started - login.succeeded - login.pending)}` : <NoData />} />
        <Kpi icon="ok" label="로그인 완료율" value={login && percent(login)}
          sub={login ? <RateSub status={login.status}>{`성공 ${count(login.succeeded)} / 시작 ${count(login.started)}`}</RateSub> : <NoData />} />
        <Kpi icon="bolt" label="첫 생성 접수 전환율" value={generation && percent(generation)}
          sub={generation ? <RateSub status={generation.status}>{`접수 ${count(generation.accepted)} / 적격 ${count(generation.accounts)}`}</RateSub> : <NoData />} />
      </Grid>
      <Grid columns="21">
        <LandingCard found={traffic} />
        <Card title="첫 생성 관찰" note="최초 적격 로그인 기준">
          <Pair name="최초 적격 계정">{people(generation?.accounts)}</Pair>
          <Pair name="168시간 내 접수">{people(generation?.accepted)}</Pair>
          <Pair name="관찰 중">{people(generation?.observing)}</Pair>
          <Pair name="168시간 지남">{people(generation?.expired)}</Pair>
          <Pair name="기존 이력 미확인">{people(generation?.unknown)}</Pair>
          <Note>기존 이력 미확인은 전환율 분모에서 제외해요.</Note>
        </Card>
      </Grid>
    </>
  );
}

export function VisitView(props: PeriodProps) {
  return (
    <PeriodView<Conversions> {...props} title="방문 및 전환율" path="conversions" subject="전환율을"
      state={({ recording }) => !recording && <Pill kind="off">기록 꺼짐</Pill>}
      detail={(found) => <ConversionDetail found={found} period={props.period} onAccessError={props.onAccessError} />}>
      <Grid>
        <Card title="집계 기준" note="한국 시간 시작 포함 · 종료 제외">
          <Note>집계 중인 비율은 조회 기간이나 결과 확인이 끝나지 않아 바뀔 수 있어요. 분모가 0이면 산출 불가로 표시해요.</Note>
          <More summary="로그인과 첫 생성 계산식">
            <Note>로그인 성공 시도 ÷ 랜딩 로그인 시작 시도. 중복 콜백은 제외하고 재시도는 새 시도로 세요. 기간 뒤 성공도 시작일에 반영해요.</Note>
            <Note>첫 생성은 권한이 있고 접수 이력이 없는 계정의 최초 적격 로그인 후 168시간 이내 접수 비율이에요. 재로그인으로 기간은 늘어나지 않아요. 접수된 요청은 그 뒤 생성이 실패하거나 취소되어도 세요.</Note>
          </More>
          <Note>랜딩 조회는 정상으로 열린 랜딩 문서만 세요. 새로고침도 한 번으로 세고, 로그인한 창업자의 접속, 창업자 사이트, 정적 파일, 상태 검사, 배포 점검은 제외해요. 페이지를 여는 검색 로봇은 포함될 수 있어요.</Note>
        </Card>
      </Grid>
    </PeriodView>
  );
}
