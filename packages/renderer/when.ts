// 서비스가 한국에서만 쓰이므로 보는 기기의 시간대와 상관없이 한국 시간으로 보여준다.
const zone = { timeZone: "Asia/Seoul" } as const;
const year = new Intl.DateTimeFormat("ko-KR", { ...zone, year: "numeric" });
const day = new Intl.DateTimeFormat("ko-KR", { ...zone, month: "long", day: "numeric", weekday: "short" });
const time = new Intl.DateTimeFormat("ko-KR", { ...zone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

// 기한처럼 시각 하나
export function moment(at: string) {
  return when(at, at).split("~")[0];
}

// 회차의 날짜와 시간. 올해가 아니면 연도를, 다음 날까지 이어지면 끝나는 날짜도 쓴다.
export function when(startsAt: string, endsAt: string) {
  const [from, to] = [new Date(startsAt), new Date(endsAt)];
  const dated = (d: Date) =>
    (year.format(d) === year.format(new Date()) ? "" : year.format(d) + " ") + day.format(d);
  const end = dated(from) === dated(to) ? "" : dated(to) + " ";
  return `${dated(from)} ${time.format(from)}~${end}${time.format(to)}`;
}
