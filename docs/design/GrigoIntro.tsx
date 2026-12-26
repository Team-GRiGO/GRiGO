"use client";

import { useEffect, useRef } from "react";

/**
 * GRIGO 로그인 인트로. 라이브러리 없이 SVG 하나로 8.45초 동안 한 번 재생하고 로고로 멈춘다.
 *
 * - 부모의 너비와 높이를 가득 채운다. 크기는 부모에서 정한다.
 * - 화면에 보일 때 시작한다. 모바일에서 부모를 display:none으로 숨기면 재생하지 않는다.
 * - '동작 줄이기'를 켠 사용자에게는 완성된 로고만 보여준다.
 */
export default function GrigoIntro({ className }: { className?: string }) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const host = ref.current;
    if (!host) return;
    let stop: (() => void) | undefined;
    const seen = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      seen.disconnect();
      stop = start(host, matchMedia("(prefers-reduced-motion: reduce)").matches);
    });
    seen.observe(host);
    return () => {
      seen.disconnect();
      stop?.();
    };
  }, []);

  return (
    <div
      ref={ref}
      className={className}
      role="img"
      aria-label="GRIGO"
      style={{ width: "100%", height: "100%", overflow: "hidden", background: "#000" }}
    />
  );
}

type Pair = [number, number];

/* 모여드는 원들: 색, 위치, 반지름, 합쳐지는 순서 */
const ORBS: [string, number, number, number, number][] = [
  ['blue',   250, 1520, 205, 160],
  ['pink',  1060,  110, 180, 110],
  ['red',     70,  560, 115,   0],
  ['white',  330,  230,  92,  60],
  ['orange',1200,  500,  88,  30],
  ['red',   1270, 1180, 108, 130],
  ['orange', 960, 1660,  72, 200],
];

/* 구슬, 별, 원은 흐림과 그라데이션 없이 단색으로 그린다 */
const GREEN = '#1fcf9f', LIME = '#CAF301';
const ORB_COLOR: Record<string, string> = {blue:'#2f5bff', pink:'#ff3d7f', red:'#ff3b4e', white:'#ffffff', orange:'#ff9a2e'};

/* 주요 시각(ms) */
const T = {TURN:1080, GO:1560, WOW:2130, UP:2500, BEAM:3080, FALL:3680, MEET:4130, POP:4960, JUMP:5700, LOGO:5980, DROP:7000, END:8450};
const HUB: Pair = [713, 939], DOT: Pair = [712.5, 1069];

/* 떨어짐과 튕김: 같은 중력으로 계산해서 높이와 시간이 실제처럼 맞물린다 */
const FALL_MS = 430, G = 2*(DOT[1]-151)/FALL_MS**2;
const BOUNCES = [150, 34, 7];                      // 튕기는 높이
const HITS: Pair[] = [[T.DROP+FALL_MS, 1]];                // [시각, 세기]
BOUNCES.forEach((h,i) => HITS.push([HITS[i][0] + 2*Math.sqrt(2*h/G), [.42,.16,.05][i]]));

const stops = (a: [number, string, number?][]) => a.map(([o,c,p=1]) => `<stop offset="${o}" stop-color="${c}" stop-opacity="${p}"/>`).join('');
/* 합체 순간 퍼지는 울퉁불퉁한 고리 */
const RING = [[1,.05,3,0],[.8,.045,5,1]].map(([r,a,n,o]) => Array.from({length:72},(_,i) => {
  const th = i/72*Math.PI*2, q = r*(1+a*Math.sin(n*th+o)+a*.6*Math.sin((n+4)*th+2*o));
  return `${i?'L':'M'}${(300*q*Math.cos(th)).toFixed(1)} ${(300*q*Math.sin(th)).toFixed(1)}`;
}).join('')+'Z').join('');
/* 반짝이 가루: [각도, 거리, 크기, 시차] */
const DUST = Array.from({length:18},(_,i) => { const f = (k: number) => (Math.sin((i+1)*k)*43758.5453%1+1)%1; return [f(12.9)*6.283, 180+f(78.2)*330, .018+f(37.7)*.03, f(4.1)]; });

const markup = () => `
<svg viewBox="0 0 1427 1959" aria-hidden="true" style="display:block;width:100%;height:100%;overflow:visible">
 <defs><radialGradient id="grigo-intro-flash">${stops([[0,'#fff'],[.18,'#f4ffb0',.75],[.42,'#dcff4a',.28],[.7,'#CAF301',.07],[1,'#CAF301',0]])}</radialGradient></defs>
 <g data-k="logo" fill="#fff">${LETTERS.map(([,d]) => `<path data-letter d="${d}"/>`).join('')}</g>
 <g data-k="haze">${LETTERS.map(([,,[x,y,w,h],imgs]) => `<g>${imgs.map(u => `<image href="${u}" x="${x}" y="${y}" width="${w}" height="${h}" preserveAspectRatio="none"/>`).join('')}</g>`).join('')}</g>
 <g data-k="temp">
  <path data-k="ring" fill="#CAF301" fill-rule="evenodd" d="${RING}"/>
  <g data-k="ball">
   <circle data-k="skin" r="175.5" fill="${GREEN}"/>
   <g data-k="face" fill="#fff"><rect data-k="eyeL"/><rect data-k="eyeR"/><circle data-k="mouth"/></g>
  </g>
  ${ORBS.map(o => `<circle data-orb r="1" fill="${ORB_COLOR[o[0]]}"/>`).join('')}
  <circle data-k="flash" r="420" fill="url(#grigo-intro-flash)"/>
  <g fill="#f6ffd0">${DUST.map(() => `<path data-dust d="${STAR}"/>`).join('')}</g>
 </g>
 <g data-k="star"><path fill="${LIME}" d="${STAR}"/></g>
 <image data-k="beam" href="${BEAM}" x="306.25" y="444" width="800" height="630" preserveAspectRatio="none"/>
</svg>`;

/* 보간 도구 */
const clamp = (x: number) => x < 0 ? 0 : x > 1 ? 1 : x;
const seg = (t: number, a: number, b: number) => clamp((t-a)/(b-a));
const mix = (a: number, b: number, p: number) => a + (b-a)*p;
const inOut = (p: number) => p < .5 ? 4*p*p*p : 1 - (2-2*p)**3/2;
const out = (p: number) => 1 - (1-p)**3;
const inn = (p: number) => p*p*p;
const bump = (p: number) => Math.sin(Math.PI*p);
const glide = (p: number) => p*p*p*(p*(p*6-15)+10);
const quad = (a: Pair, c: Pair, b: Pair, p: number) =>
  [0,1].map(i => (1-p)**2*a[i] + 2*p*(1-p)*c[i] + p*p*b[i]) as Pair;
const cubic = (a: Pair, c: Pair, d: Pair, b: Pair, p: number) =>
  [0,1].map(i => (1-p)**3*a[i] + 3*p*(1-p)**2*c[i] + 3*p*p*(1-p)*d[i] + p**3*b[i]) as Pair;

/* 가고 싶은 곳. 실제 위치는 아래 스프링이 뒤따라가며 만든다 */
function wantBall(t: number): Pair {
  const y = 7*Math.sin(t/330)*seg(t,1000,1400);    // 가만히 있을 때도 숨 쉬듯 떠 있음
  const p = t < T.GO ? cubic([1205.5,1777.5],[900,1735],[560,1570],[399.5,1348.5],glide(seg(t,-90,960)))
    : t < T.UP+60 ? quad([399.5,1348.5],[440,930],[713.5,664.5],glide(seg(t,T.GO,2160)))
    : t < T.FALL ? quad([713.5,664.5],[620,786],[713.5,907.5],glide(seg(t,T.UP+60,3080)))
    : [713, mix(907.5,HUB[1],glide(seg(t,T.FALL,4100)))];
  return [p[0], p[1]+y];
}
function wantStar(t: number): Pair {
  const y = 9*Math.sin(t/290+1);
  const p = t < T.UP ? quad([1228,260.5],[1310,1230],[713,1047],glide(seg(t,1470,2110)))
    : t < T.FALL ? cubic([713,1047],[1290,1090],[1290,470],[713,525],glide(seg(t,T.UP,3090)))
    : t < T.JUMP ? [713, mix(525,HUB[1],inn(seg(t,T.FALL,T.MEET-30)))]
    : [711.9, mix(HUB[1],150.9,glide(seg(t,T.JUMP,T.JUMP+260))) - 34*inOut(seg(t,T.DROP-230,T.DROP-20))];
  return [p[0], p[1] + y*(t < T.FALL || t > T.JUMP+300 ? 1 : .3)];
}
const eaten = (i: number) => T.MEET + 330 + ORBS[i][4]*2.3;   // i번째 원이 별에 닿는 시각

/* 4ms 간격으로 한 번만 미리 계산해 두고 재생 때는 읽기만 한다 */
const STEP = 4;
type Key = 'bx'|'by'|'bs'|'bq'|'yaw'|'pitch'|'eye'|'mouth'|'sx'|'sy'|'ss'|'sq'|'sr';
type Row = Record<Key|'bvx'|'bvy'|'svx'|'svy', number>;
let cache: Row[] | undefined;
function simulate(): Row[] {
  const [b0,s0] = [wantBall(0), wantStar(0)];
  const spring = (x: number, w: number, z: number) => ({x, v:0, w, z});
  const S: Record<Key, ReturnType<typeof spring>> = {
    bx:spring(b0[0],17,.74), by:spring(b0[1],17,.74), bs:spring(270.5/175.5,14,.9), bq:spring(0,25,.24),
    yaw:spring(-2.1,13,.72), pitch:spring(-.1,13,.72), eye:spring(56,24,.5), mouth:spring(0,24,.5),
    sx:spring(s0[0],18,.78), sy:spring(s0[1],18,.78), ss:spring(0,24,.42), sq:spring(0,27,.22), sr:spring(-90,12,.7),
  };
  const kick: [number, Key, number][] = [[1090,'bq',2.2],[2085,'bq',2.6],[T.WOW+35,'bq',-4.2],[T.WOW+35,'by',-1150],[3170,'bq',2.4],
    [2120,'sq',2.4],[3130,'sq',-2.4],[T.MEET,'bq',5.2],[T.MEET,'by',420],[T.POP,'ss',3.2],[T.POP,'sq',2.5],
    ...ORBS.map((_,i): [number, Key, number] => [eaten(i),'ss',2.1]), ...ORBS.map((_,i): [number, Key, number] => [eaten(i),'sq',i%2?1.6:-1.6])];
  const keys = Object.keys(S) as Key[], rows: Row[] = [];
  for (let t = 0; t <= T.END; t += STEP) {
    const [bx,by] = wantBall(t), [sx,sy] = wantStar(t), fed = ORBS.filter((_,i) => t >= eaten(i)).length/ORBS.length;
    const lx = S.sx.x-S.bx.x, ly = S.sy.x-S.by.x;
    const want: Record<Key, number> = {
      bx, by, sx, sy, bq:0,
      bs: t < 1500 ? mix(270.5/175.5,1,glide(seg(t,-90,900))) : 1,
      yaw: t < T.TURN ? -2.1 : .7*Math.max(-1,Math.min(1,lx/720)),   // 별을 계속 쳐다봄
      pitch: t < T.TURN ? -.1 : ly < 0 ? .42*Math.max(-1,ly/900) : .24*Math.min(1,ly/500),
      eye: t < T.WOW ? 58 : t < 2820 ? 79 : 50, mouth: t > T.WOW && t < 2860 ? 1 : 0,
      ss: t < 830 ? 0 : t < 1470 ? .336 : t < T.FALL ? mix(.336,1,seg(t,1470,1900)) - .16*bump(seg(t,T.UP,3090))
        : t < T.JUMP ? mix(mix(1,.6,inOut(seg(t,T.FALL,T.MEET))),1,fed) : mix(1,.325,inOut(seg(t,T.JUMP,T.JUMP+340))),
      sq: t > T.JUMP-190 && t < T.JUMP+10 ? .13 : 0,                    // 뛰기 전 움츠림
      sr: t < 830 ? -90 : t < 1470 ? 0 : t < T.UP ? 90 : t < T.FALL ? 0 : t < T.POP-300 ? 0 : t < T.POP+60 ? 90 : 120 + 9*Math.sin(t/210)*seg(t,T.JUMP+300,T.JUMP+600),
    };
    const row = {bvx:S.bx.v, bvy:S.by.v, svx:S.sx.v, svy:S.sy.v} as Row;
    for (const k of keys) row[k] = S[k].x;
    rows.push(row);
    kick.forEach(([at,k,v]) => { if (at >= t && at < t+STEP) S[k].v += v; });
    for (const k of keys) { const o = S[k], d = STEP/1000; o.v += (o.w*o.w*(want[k]-o.x) - 2*o.z*o.w*o.v)*d; o.x += o.v*d; }
  }
  return rows;
}
function at(t: number): Row {
  const track = cache ??= simulate();
  const f = Math.max(0,t)/STEP, i = Math.min(track.length-1,Math.floor(f)), a = track[i], b = track[Math.min(track.length-1,i+1)], o = {} as Row;
  for (const k of Object.keys(a) as (keyof Row)[]) o[k] = mix(a[k],b[k],f-i);
  return o;
}

/* host 안에 SVG를 만들고 재생한다. 돌려주는 함수를 부르면 멈추고 비운다 */
function start(host: HTMLElement, still: boolean) {
  host.innerHTML = markup();
  const el: Record<string, SVGElement> = {};
  host.querySelectorAll<SVGElement>('[data-k]').forEach(n => { el[n.dataset.k!] = n; });
  const all = (s: string) => [...host.querySelectorAll<SVGElement>(s)];
  const letters = all('[data-letter]'), orbs = all('[data-orb]'), dust = all('[data-dust]');
  const haze = [...el.haze.children].map(g => [...g.children] as SVGElement[]);
  let raf = 0, now = 0, last = 0;

  const N = (x: number) => +x.toFixed(3);
  const move = (n: SVGElement, s: string) => n.setAttribute('transform', s);
  const put = (n: SVGElement, x: number, y: number, s = 1, r = 0) => move(n, `translate(${N(x)} ${N(y)}) scale(${N(s)}) rotate(${N(r)})`);
  const show = (n: SVGElement, o: number) => { n.style.display = o <= .001 ? 'none' : ''; n.style.opacity = String(o); };
  const set = (n: SVGElement, a: Record<string, number>) => { for (const k in a) n.setAttribute(k, String(N(a[k]))); };
  /* 빠른 방향으로 늘어나고(속도), 위아래로 출렁임(q) */
  const jelly = (vx: number, vy: number, q: number, gain: number, max: number) => {
    const st = Math.min(max, Math.hypot(vx,vy)*gain), a = N(Math.atan2(vy,vx)*180/Math.PI);
    return `scale(${N(1+q)} ${N(1-q)}) rotate(${a}) scale(${N(1+st)} ${N(1-st*.62)}) rotate(${-a})`;
  };

  /* t(ms) 하나로 화면 전체가 결정된다 */
  function render(t: number) {
    const c = at(t);

    /* 초록 구슬 */
    const bs = c.bs*(1-inOut(seg(t,T.MEET+40,T.MEET+380)));
    show(el.ball, bs > .01 ? 1 : 0);
    move(el.ball, `translate(${N(c.bx)} ${N(c.by)}) scale(${N(bs)})`);
    move(el.skin, jelly(c.bvx,c.bvy,c.bq,.00009,.13));

    /* 얼굴: 구슬 표면에 붙어 있어서 고개를 돌리면 가장자리로 갈수록 얇아진다 */
    show(el.face, 1-inOut(seg(t,3600,3860)));
    move(el.face, `scale(${N(1+c.bq)} ${N(1-c.bq)})`);
    const blink = 1 - .93*Math.max(bump(seg(t,1425,1545)), 0);
    ([[el.eyeL,-1],[el.eyeR,1]] as const).forEach(([n,side]) => {
      const lon = c.yaw+side*.275, lat = -.155+c.pitch, w = 37, h = Math.max(5,c.eye*blink)*Math.cos(lat*.8), face = Math.cos(lon);
      show(n, seg(face,.04,.2));
      set(n, {x:-w/2, y:-h/2, width:w, height:h, rx:Math.min(w,h)/2});
      move(n, `translate(${N(175.5*Math.sin(lon)*Math.cos(lat))} ${N(175.5*Math.sin(lat))}) rotate(${N(Math.atan(1.5*Math.sin(lon)*Math.tan(lat))*180/Math.PI)}) scale(${N(Math.max(.05,face))} 1)`);
    });
    const ml = .277+c.pitch;
    show(el.mouth, c.mouth > .03 ? 1 : 0);
    set(el.mouth, {r:Math.max(0,22.5*c.mouth)});
    move(el.mouth, `translate(${N(175.5*Math.sin(c.yaw)*Math.cos(ml))} ${N(175.5*Math.sin(ml))}) scale(${N(Math.max(.05,Math.cos(c.yaw)))} 1)`);

    /* 모여드는 원들: 빠르게 들어와 느려지며 맴돌다, 하나씩 빨려 들어감 */
    ORBS.forEach(([,ox,oy,r,delay],i) => {
      const t0 = 3300+delay*1.6, t1 = eaten(i), p = clamp((t-t0)/(t1-t0)), go = 1-(1-p)**2.6, k = seg(t,t1-400,t1)**2.6;
      const ux = ox-HUB[0], uy = oy-HUB[1];
      const dist = Math.hypot(ux,uy)*mix(1.85,.72,go)*(1-k);
      const a = Math.atan2(uy,ux) - .3 + .55*go + 1.15*k;
      const wob = 1+.035*Math.sin(t/120+i*2);
      show(orbs[i], p > 0 && p < 1 ? seg(t,t0,t0+140) : 0);
      put(orbs[i], HUB[0]+Math.cos(a)*dist, HUB[1]+Math.sin(a)*dist, r*mix(1,.3,k)*wob);
    });

    /* 합체: 번쩍, 고리, 가루 */
    const f = seg(t,T.POP-260,T.POP+420);
    show(el.flash, f < 1 ? bump(Math.sqrt(f))*.8 : 0);
    put(el.flash, HUB[0], HUB[1], mix(.4,1.2,out(f)));
    const g = seg(t,T.POP-20,T.POP+760);
    show(el.ring, g > 0 && g < 1 ? .26*(1-g)**1.5 : 0);
    put(el.ring, HUB[0], HUB[1], mix(.45,2.7,1-(1-g)**2.4), 25*g);
    DUST.forEach(([a,d,s,lag],i) => {
      const p = seg(t,3750+lag*650,4650+lag*300), q = seg(t,T.POP,T.POP+520+lag*380);
      const r = q > 0 ? mix(60,d*1.35,out(q)) : mix(d*1.7,60,inOut(p)), th = a+.8*p+.25*q;
      show(dust[i], (q > 0 ? (1-q)**1.3 : bump(p)*.8)*(.6+.4*Math.sin(t/55+i*3)));
      put(dust[i], HUB[0]+Math.cos(th)*r, HUB[1]+Math.sin(th)*r, s, 0);
    });

    /* 별 */
    let x = c.sx, y = c.sy, s = Math.max(0,c.ss), r = c.sr, vx = c.svx, vy = c.svy, q = c.sq;
    const shake = seg(t,T.POP+90,T.JUMP-60)**.8*(1-seg(t,T.JUMP-60,T.JUMP+40));   // 점점 참지 못하고 떨림
    r += 8*shake*Math.sin(t/19); x += 7*shake*Math.sin(t/16.5); y += 3*shake*Math.sin(t/13);
    if (t >= T.DROP) {                              // 여기서부터는 중력
      const o = at(T.DROP), d = seg(t,T.DROP,T.DROP+FALL_MS);
      x = mix(o.sx,DOT[0],d); s = mix(o.ss,.169,d); r = mix(o.sr,180,inOut(seg(t,T.DROP,HITS[1][0])));
      y = mix(o.sy,DOT[1],d*d); vx = 0; vy = 2*(DOT[1]-o.sy)*d/FALL_MS*1000; q = 0;
      const n = HITS.filter(h => t >= h[0]).length-1;
      if (n >= 0) {
        const tau = t-HITS[n][0], v0 = n < BOUNCES.length ? Math.sqrt(2*G*BOUNCES[n]) : 0;
        y = DOT[1] - Math.max(0, v0*tau-G*tau*tau/2); vy = n < BOUNCES.length ? (G*tau-v0)*1000 : 0;
      }
      HITS.forEach(([h,p]) => { const u = t-h; if (u > 0) q += .5*p*Math.exp(-u/70)*Math.cos(u/34); });
      const rest = 1-seg(t,HITS[3][0],T.END-60); q *= rest;
    }
    /* 떨어지기 직전, 살짝 떠오르며 한 바퀴 돈다. 360도라 끝난 뒤의 각도는 그대로다 */
    r += 360*glide(seg(t,T.DROP-600,T.DROP+60));
    show(el.star, s > .004 ? 1 : 0);
    move(el.star, `translate(${N(x)} ${N(y)}) ${jelly(vx,vy,q,.00006,.24)} rotate(${N(r)}) scale(${s.toFixed(4)})`);

    /* 빛: 별에 매달려 같이 흔들린다 */
    const b = out(seg(t,T.BEAM,T.BEAM+300)), bo = b*(1-seg(t,T.FALL-90,T.FALL+130));
    show(el.beam, bo);
    move(el.beam, `translate(${N(c.sx)} ${N(c.sy-7)}) rotate(${N((c.sx-c.bx)*.12)}) scale(${N(mix(.5,1,b))} ${N(mix(.12,1,b))}) translate(-706.25 -518)`);

    /* 로고: 넓게 흐릿하던 글자가 가운데부터 선명해지며 간격이 조여진다. 별이 닿으면 옆 글자로 충격이 번진다 */
    const loose = .085*(1-seg(t,T.LOGO,T.DROP+60))**3, calm = 1-seg(t,T.END-260,T.END-40);
    LETTERS.forEach(([cx],i) => {
      const far = Math.abs(cx-712)/449, t0 = T.LOGO+far*300, p = seg(t,t0,t0+620);
      const fade = inOut(clamp(p*1.7)), blur = 3*(1-p)**1.4;   // 3 = 가장 흐림, 0 = 선명
      const layer = (k: number) => fade*clamp(2-2*Math.abs(blur-k));      // 단계가 바뀔 때 어두워지지 않게 겹침
      let dip = 0;
      HITS.forEach(([h,pw]) => { const u = t-h-far*85; if (u > 0) dip += pw*Math.exp(-u/115)*Math.sin(u/42); });
      dip *= calm*(1-.62*far);
      const press = i === 2 ? .3*dip : .05*dip, sink = i === 2 ? 0 : 20*dip;
      const m = `translate(${N((cx-712)*loose)} ${N(sink)}) translate(${cx} 1232) scale(${N(1+press*.5)} ${N(1-press)}) translate(${-cx} -1232)`;
      move(letters[i], m); haze[i].forEach(n => move(n, m));
      show(letters[i], layer(0));
      haze[i].forEach((n,k) => show(n, layer(k+1)));
    });
  }

  function tick(ts: number) {
    now += last ? Math.min(ts-last, 50) : 0;       // 탭을 숨겼다 와도 건너뛰지 않음
    last = ts;
    if (now >= T.END) return finish();
    render(now);
    raf = requestAnimationFrame(tick);
  }
  function finish() {                              // 로고와 별만 남기고 정리
    render(T.END);
    [el.temp, el.haze, el.beam, host.querySelector('defs')].forEach(n => n?.remove());
  }
  if (still) finish();
  else { render(0); raf = requestAnimationFrame(tick); }
  return () => { cancelAnimationFrame(raf); host.replaceChildren(); };
}

/* ───────── 미리 만들어 둔 이미지와 글자 모양 ───────── */
/* 별 모양 */
const STAR = 'M-151.07 20.7C-170.28 13.59 -170.28 -13.59 -151.07 -20.7C-90.67 -43.05 -43.05 -90.67 -20.7 -151.07C-13.59 -170.28 13.59 -170.28 20.7 -151.07C43.05 -90.67 90.67 -43.05 151.07 -20.7C170.28 -13.59 170.28 13.59 151.07 20.7C90.67 43.05 43.05 90.67 20.7 151.07C13.59 170.28 -13.59 170.28 -20.7 151.07C-43.05 90.67 -90.67 43.05 -151.07 20.7Z';
/* 별빛 */
const BEAM = 'data:image/webp;base64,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';
/* 글자: [중심 x, 선명한 path, 이미지 영역, 블러 약→강 이미지] */
const LETTERS: [number, string, [number, number, number, number], string[]][] = [[265,"M267.622 1130.08H368.814V1161.09C358.593 1213.56 316.003 1234 264.215 1234C198.797 1234 162 1190.05 162 1135.53C162 1077.95 198.797 1034 264.215 1034C320.773 1034 355.867 1058.19 364.044 1102.82H329.973C323.84 1074.2 302.715 1064.66 264.555 1064.66C215.833 1064.66 196.072 1090.22 196.072 1135.53C196.072 1177.78 215.833 1203.34 264.555 1203.34C298.286 1203.34 326.566 1196.52 333.721 1161.09H267.622V1130.08Z",[87,959,357,351],["data:image/webp;base64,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","data:image/webp;base64,UklGRv4EAABXRUJQVlA4WAoAAAAQAAAAWAAAVwAAQUxQSKAEAAAdCQNp2zBa7l/0/luI6P8E5D1oA1A98VKATQV+uSW5rRrfkiRZkiTZVvXlz/uz793mdTGPfOwL6QcQyLsAPTfYB3i8R0zABPyUf1P5O/zdj0YQKQUi6Ecgwu8BChHXv5HoSwn9CSiGIMCQDAF9FYkFXXLBhMIaRv/K7CtIigu4hLSzgkMAh+ZrxB/0kAtgIDgm1xiYZ0Z6Nzccl2z/Yot2FEFsiWi2eGuJ+aN2GWjwSCWCAgtiUbx3rASzNvihJoxZbX1QBYLZ3ieBFJlqpiaYQUdW3VUQHXmjXzjETMwQ7TAbcOlxVwhC38UBJKhjM8ZUMqMuLv4sgsybROJIRUNMmYWN2Ma+woAWuy9naRCSYWjWWl7XAIrKDhiL0G3gxzZbJtrPd/kQEnGenADElHAw7vcggIxC7CywxhruVBYYeKRY9nSXWbX0SLZHVtFlkGGMyQwbmTB26CY4srGkQA+ga6yADA0MZckpUuiujaZHvkPbQRE0wBhpGwjGOV5g4SaHEMR1NIGdreWqONtIRDNMgBp2j0P69KAOkS3QvLjKGMA0ESTqyL1b0D626EDykeSlCLPaDBUNO8sq95oG26oU0Xwz/Eqp1mYsbVnQe9hCF9WssuTXCzVCKLs0uzdJG3wjmJPnkZ8V8UVJAeuyznHEW2yPbgvLBCPxWmhfCE4p+vAweMa4V5hVFqWDZ/2ZeETAAoXWFbRzBrpFkKaktOJnE+dZtQfIYJf10c+ZT4fotzNgkGIrAn0BAfvswywIbK1rxzlzpuHOFvCUCrPF6zgLsvJNgBKPEHQOc4a6AcJBgIXP0njBPiU+uACFluzQNDGT3QFlLDlPsXFtrAYWERADITnRDgw3hxm4sxM/P/OhsY3XIiJ+LKW4NYJYdgeUnEvkOdM5688AiqUoSjckJQqyEsx2gan5BCe7iDws6JE17nWyUHGZbYyXOXWmUwiEgru6aQ/eU44KalCWCdB0OjSdi9Wjrmpr4i1AhC7zXAp5WQ2HCQZISldNRlPviAhFHykKupSdgWcGIBgBWWCcNewGirPCI1g2nkWADhoBQTA2C+RQi3JjQoy7aNoQFkQAuzQKVLMcghouewfMgD6zqjPfH4mXl3XRCRL4M6jj2TGUW0sG87HV/cCAUoC6xAoMA000Q63gPdsxeNo1Ys8ipShoS5HhDDU0A/hwcwOz4sLKzy8BrDohQch07EgQ3gREsSrSRRcRQGedgrEIhhrbZ7k5OKYCGqKiCCzGRA3gyMQEGt4FQTCr1hKx4rJmRszsMUEKxhbvi3DYMGFEaUHAYEIss7QMeUvpgG2MMjksLAm0MUwromHt8OgbBGyMpP+PPcloQpTMmpuLOxhLvGdAko10cgYPvADhiUclN7bkbaONpGmY7EhFbu48Cw/ujpm8ETgsTtQ0Jyfiuiw9D7sIRtA7oVkWU/HJgRh0V5UFPWby5tJDHqgjUySiCyttg7y/tJKzTsGkAbK5kgRT70dLrk8jOcJpFVpGjBi+hLRmfIdcfRoQkobJ4ouG4yz1FBILTDIkxRcOGQQUMGJPUCe+eCaMgoAETckPMbleoJAfq/wbQFZQOCA4AAAAsAQAnQEqWQBYAD5RKJJHI6KhoSDoAHAKCWkAAAd2VXy9xp7yb6dOnTp06dN8AAD+/KgAAAAAAAA=","data:image/webp;base64,UklGRnYCAABXRUJQVlA4WAoAAAAQAAAALAAAKwAAQUxQSCYCAAAdX6AgABmG/o3ZX4mISPDVD8nZ9sZx81N5HkyOAJVHuYpUCoglOwV4qSAuAMwC2rc5kXIDI7mC2E4DS5uzZGsgov8TgP+UD9DvMIMZpCA6ieEaSSmRbZOewJDQC4PMNhuiY05C8I10WkoppkeYpW2juKRUa81Eh5zEMXoB03Zb51r0ALNMYxQFObbdMmeiPcg4tl7N0DuxZbnL2HchDjHVmiGjR5kX071exsnV5bF0YRxaq3eZADDi5NP68nCnYboaXNmZAoDEQXY/fj5llulq8GrWEcD9Wfi0/Pw+E3yYpuiIDACa2OrTr6fMPUuMrcAAwPVBtt9e5rfiG8fv+yZBAaDxUtb1XsbYw5wwtCOAWZytM2QYPNQAIgOQhEG10Nk4eZipmpEC3DG2umEZo3cgqqUoTmRuYnAuba1mA6BJ0XOTHDnnRbQWIwI6MrgYoWbcB6f6OgOAqlEYo8/5jliETHEwm8n5uddlKSrQTgUOIK2bD5e3Q6rzTJY7DSIAkEvlq5sLV5Zal5I5RgdAt7uql7cXb7TW9XG1EFsPAFaXTfh4O3yy5elpJZmiAFDN88zT9VVv9fHpnsZD0N1Sc7xsX6W6POR+HFq3R7asufPRo9RM4XIMB1DyPGcEBplJfDcI9hW7ulYCElTCFKM7ALJdrdXQoZfxLMoR1VLmbAQnIUbvcLTb5JKzgiV4LziuMCtqyUkjglMVpoaOmQWnKzoiwOH3Ff8mVlA4ICoAAAAwAwCdASotACwAPlEokUYjoqGhI4gAcAoJaQAAG4G9Pg4AAP78qAAAAAA="]],[527,"M566.854 1040.81C599.904 1040.81 617.962 1061.26 617.962 1098.05C617.962 1119.52 611.829 1135.19 600.585 1145.07C614.554 1162.45 621.369 1191.07 621.369 1230.93H587.297C587.297 1175.4 575.713 1156.32 539.938 1156.32H467.365V1230.93H432.612V1040.81H566.854ZM467.365 1125.31H550.159C571.965 1125.31 583.89 1115.77 583.89 1098.39C583.89 1081.02 571.965 1071.48 550.159 1071.48H467.365V1125.31Z",[357,965,340,341],["data:image/webp;base64,UklGRjoFAABXRUJQVlA4WAoAAAAQAAAAhwAAhwAAQUxQSMUEAAAdCYZt20aCYt1/t//A7f0LRPR/Avjput5LAjhaPSCgXmpVLxSQJGdrA1nO9o7WGY3zfKW1riiA5qSOo9nrOPm8xpJsa3PbSFl91KrbjVXUrvqOkNMkgXHePzmtF19O9cXNKfNbADCPmIAJ+CbfqfdnIM/xbwGzIz/HLzV5ChRayD50fiVXP4UI/AuhIc8XX69f+4Xm4Q1CmX/qCkzIszH+8Jry4aJBWFkUSTf9bDTA40EkQFn8TWAu59lUkicw6WbyR/V76L9gxScrVkEeLxGa6eZPfqdjYZ6Mslqe0ECAdGYaAz7ZE4sQJskQZOqgtmM6NqaDRwYJoVpSu+Ij5NtJXCsp3A2LkrpHFymaTj4ipLLUWuxl4crY9yhJLrpzuwWky79bRvdirTX8hvegQ+zJNdPJRzT/cBqLfdTzU37s+yAQ6J5pkq2GZWVlN9717ut1n6DWEru741a8ON8d3Aeq3nHupFin/lXhBOINIWfSFfdByw73rqif5UkBfpB2NZGdFEzfR2LNmpynNcXSDdKfCWYnNus+BMZkEUPWCXI7tTrGPXnIdlJ0Gs+10cK50p1j2WyuoVbVDbRLOhxvTF/te7EZXNDkeLT7alaVQAS5zeGAMylLbm0VmiPuhrjwhoiQI8qtiw8VEg446XYt8hE2R2zoGc7lhl0IOSDkdcFa3MZQRfcRNX2lztoASkwOJnGK6e7zdKMjb+jZjdgV79Y0YrpYi00H10p6JxJiVu4RSaoNS5MTNwJZVensxeSqk7uYQGl9sgTZTsK7Khf7mMyPcr65d3u+Pav5ota1mNkJuucieI9oWymrqq/JVkjWKpKdCMRQuYdJVbRwuvk47blqmv0s6izuK6h0wsehXasI+2mtsrxPLyLhi2OyzqJ3BPDP/oJH/5d0Lc9c7ssTil3nguHozyv1PuvK0clr/Px/hX01d4vfiuS6fsh6rz2xKPourSHilyTX65V6n6f7YfU7U3cIJgFM4QfM60q9P2VHqz8b+g6ODW1nYX2QeE19luheyOesTq+v1mWbppupxdoiM75r2Yu9TLWh6K9WVxnJMD2slS3CeK4KtRfSpMI9pYLO5DX5EhvWG3QnYmbONl8tK2CJ/nBdV3CLTtdnlewFUDTy1Q0opvS9oJtsYMgf5Azuxv0NAilRus1GTPy9WXKwCeiYCluE+qmpwyGGtsYtCZzYHsxt7J+sbNFF7C48ntX6fagtO6kQOWCrT0RvIiTIAVttzlBsJtghHg/YZVWbG+jUYDweC8rUuNE4NpUDMsmyV25iJDgeD0ZTsEHbQuSI6MIavXEkY+WImhS9+DDJu8MhG1xjbrrAi9QR1RjyD8Pm979HojkiY9OwNpIQwOMRk4aVDZgOxRFLbCLeNOmQOiKykoQCiCRIPKKiu2vlBrp6+h/CITdUSG04ZeLTGPMlIY9VpFU2m4k8q2hocxOaHvqhrFPMTchc8zzLSlXYDL+10ucDLVdd78hmZ9o8y6q3lG7N1GsqPoy+kdeZD3oyVc+h73N1ma3MtJw8rghcbsgMlE/CTeNGGMJnHicrRIrN1JDTJ6E8gYvtVt7hccVXsZINKE55VkUus6We4YHjtS5kW6niiYUOH8tjx6uIW6gcdgjfpRMAVlA4IE4AAABwBwCdASqIAIgAPlEokkcjoqGhIGgAcAoJaW7hdUAAO6HVUmyYh1VJsmIdVSbJiHVUmyYh1VJsmIdVSbJiHVUmyYgwAAD+/79AAAAAAAA=","data:image/webp;base64,UklGRo4EAABXRUJQVlA4WAoAAAAQAAAAVAAAVAAAQUxQSC8EAAAdd6CobRuo5U+4v2sDEREJfvmBkrZ/btvmP3DKH/RmBm5gKorrTiQoP9myepvHLLmAqX3KAf5Q2oBp4A6AUpQdi9vSYjmATekA9QAptwAEjJbJKqL/EwD/12ScF0MkNZxrmlYkpH1AVMG2HJuzfGiGOIoQVdxuuqIA04N4mgRUjG81WtuumU/6MpkvXgZYCJzmsG9ouYhR9HLx9LeRLMS3mjvbt1kujgClN28OZxILsSe9vgNAOYDtwjjcnK5GVAQq1V6XMSzTRYzfdyxc/LaeYyHNvv3WNRlKnTI4gGFXXSP8e5MEWIQbtg00m5TMDOKW5bm1GjvYzK9CYWbwcTx7OpEZ4AvH6/VrbrRcRliIg4/Tw81UxxS/7zut9rB9Z/xqERcDAFqcHv0ashSBZTeGg0HLSJYTX0X4enW0JzEFPkDtyc6w9laYvF9SoU9PV0kJ0gyBf9LtfNayKY5JRRgs5jNiKSRC0/uq57kURErMKJlKxBQwPR7brW5NiFiiCqJ9WUbINGWkW5Ubrk38vTIqACqPCbJpDAEYjvY1hD4ofoAXACBHzkA9B18Qy0KNcxkhAlfEhE22nqFZ99k4+iGWwAWp4FaVX/FZRlnYhvx1/sMINKapYIZbq3BIcw5X/Fd/bRaybBug0qq0Hl7fZSniAsLZ0dFixMU1TYVRH/aaFmSOOU5PztbPYuHZoJLX+jueluWDTM7PTudXLe8KU8Ch2xzcrugpS4fpwdP1ehlUGjaotKyBc51pqVDs0+z18nim2zVDCWO2x31IczBpfxT/MCfHUUMMx1DO4kwzKZSBLq4xJWaQ/BBQhs8M2zW4TxwFKA0nb1aJzACr8qlXc4VBfqCE6NXZ2SzrPogb/V7Nc3igl1ABhLPDw6eEqTET9cftna77dbAIQSXNTld7JQAAbiKy7nDYbrGX0wBV6JPZaoop8kM0xVe9wfa1YDYhFVCa/lBCBACQEAem+2jQdsJZSVdB/g+hJJYCGR3ISnfYvDaOE1IB0a40ETIxSGLzce2hS/sjqQQQiGEG/Rnt6U7r9g2xRyU1uTGOR5VG0yY/MfGyKJwiuo2qiKMxXHoUxrzqGLtQkpdnTiTZjstliHhpVI5A2AYjlFAYwQSf54GIpDAsDSQWkhD4nDPGLiI/AJ079xkxLEAyDlHYmm1eBBiMJDevGwyK6vF0hNz1vtZyyMk0lka1eoUXmUSnB7rz+eMq5NTjp091q9mq7hYgOn36LKg8fOTxHOFis0qcbqdmF5HL81Wp/qRz5+uLiA7+Xe1VesNtrQDEJ5t10GgPb2sXQXi8+Ve/3++0RZFodjYPrgxbt1kOOTpaJna37xkFiKbzmb7VuOPkwTj5bWR5zWusAMgoDnBLVDXISTKZELcdA4oSRRHANQG5KJQ6GAYrBIgmAEJ+IhMAQSmBQoL/yAEAVlA4IDgAAACwBACdASpVAFUAPlEokkcjoqGhIOgAcAoJaQAAB3ZVfL3GnvJvp06dOnTp03wAAP78qAAAAAAAAA==","data:image/webp;base64,UklGRlACAABXRUJQVlA4WAoAAAAQAAAAKQAAKgAAQUxQSAACAAAdT6AgABmG/o3ZX4mISPDV3aCc7X/cNvr+Wf68/gHlQa5c/OQck2lg6yAN/JGZAXTkXAClAZNTwRSs7BVE9H8C+MMF5E5Bv2OWTPROtGT/Vg4hGALqroP6nb2xGCUoSPFWiiqAXOZ54j7V1uvgd3HaligoUPpxawrIuH5cn2VI/sX7eVxVwcK2PQRtLmPK+/Ffb4BNj+9maUVV5sDtPItDntY17vVaZZoW2c9bVTBZ4pfy/+EaHrZlfzruCCFy3G4D0/uPr571a3WwFMT7eW1my6dNvJekIGblqXclPK5rKLs6YOBaXVWezUF4XfimkCWBJUc9801LYQwiot5a0WTfQMZ5mgzf+9HJ8o1sMVyeiTH0r3Ww8A3EogXJsrfWMeQbZENSAlfF+Lan5gUIowS+m7TVXh0b5zVKRu/QfvResLA9bEEL9763/rUOzrx+enjm7oBT2q3Votj6eQtZk4J6La06qmlalouogue2VyV53l3mdSZnoAzXRpCg2tTmKQrAcDwNFi+S91qHaXkcAd2Paw3rGtLQzyLrEg28HOfwdp1j3p9uV1uW+Ay89bPFbQlS+lnTulwMUjtuw7guUXM/DnvcJsC1H2rLbJTWa4prEKC0WsIUA7rXIY3Pngv4v1rUJGQYSpMwmgKpqNpoiueCyrMM4J4hAyiKKd9Wvuv8VlZQOCAqAAAAMAMAnQEqKgArAD5RKJFGI6KhoSOIAHAKCWkAABuBvT4OAAD+/KgAAAAA"]],[712,"M695.31 1113.84H729.381L729.382 1230.59H695.31L695.31 1113.84Z",[620,1038,185,268],["data:image/webp;base64,UklGRjQBAABXRUJQVlA4WAoAAAAQAAAASQAAagAAQUxQSNUAAAAdgCRJkqMos3oEYpb/v3P0NFTlpTj1mbWImAD8PifAbwKgZkgWI5iIEa5ophv6oZgShNf6jmiDNtyn+2BMFNe+HVVqowzTaxpLhve1zmt1tFnG599zKEgV57bsNdQE2Y+3sSe/fM7z+gTapJXS0ZRQ7v6RGgGMpJgICEH4l7kkQAkBku24hzuYiFaKGdtQeD0vDyW0brwNxdqA123ZqyMv4/R8jGxDca7zerkSK7fpNfXN1H09rsho42MaDY3Gp75PF3Lrht7YihQeISaikWhYAqDktzUAVlA4IDgAAACQBACdASpKAGsAPlEokkcjoqGhIOgAcAoJaQAAB3ZVfL3GnvJvp06dOnTp0cAA/vyoAAAAAAAAAA==","data:image/webp;base64,UklGRmYBAABXRUJQVlA4WAoAAAAQAAAALQAAQgAAQUxQSBMBAAAdb6CobRuo5U+4v2sDEREJftm2Abfa9tbJ97v61UkmdzcwgOMCeQGbBcB7/GTJpFs6TECmdFwgTQCsI7UuI/o/AdjFEmkImEO0NjnAWQmhJM7TYOAU++moWE9y7v1tIH7I15sNTFbzEfvpuNGrXr/+LR+sHxXOe00z/f8dKT8klXbzarpevoG9dFTvlM1kPu8r+JtSaf8ye3uzEhIlhuzAOQRq5GKwUuAAkAYggp2/gAGiIDl2Aq0NKMBmgwEoiQ0Cs+HbiIulNK/9xM7m45O42UjID26+/VC1Tms/gH9WfwtVO+ue5vxksNouuHbRSskP7n0z42K3ESIynY5UUq4YBFrb7yNKYgqRLBM2kUEwM2PnCQBWUDggLAAAAHADAJ0BKi4AQwA+USiRRqOioaEiKABwCglpAAAQN1NQBXiFMAD+/KgAAAAA","data:image/webp;base64,UklGRi4BAABXRUJQVlA4WAoAAAAQAAAAFgAAIQAAQUxQSOAAAAAdN6AgbQOm9W95x0ZEBGp+QK5tR2r0hMVe4tB7KHcEkIA4R7XvAYjAOP8cZmcQ0f8J4KMCes9AYkFvFjfQXADr3SUyewV87ExrTYBuLM3Ppa6ADGX29djaAPO5NHHdU2+m2df9qMAylvMpjz0DzEvxddtUwWzs5HetCWA+mtZQBUREInIBMAwUvXk+CBDkRlXVzPubyBVzE4GItaZ3xYDQbWtt6hqB/nLZc5yKA5H7Xof53N05ru1YZhfQn2Nrh6k0ALUeP8258xvd8uvb78RvZPrgC0CfKdG43gSo8Vh5J1ZQOCAoAAAA8AIAnQEqFwAiAD5RJpBGI6IhoSVoAHAKCWkAAClDbfAA/vyoAAAAAA=="]],[899,"M900.736 1130.08H1001.93V1161.09C991.707 1213.56 949.118 1234 897.329 1234C831.912 1234 795.114 1190.05 795.114 1135.53C795.114 1077.95 831.912 1034 897.329 1034C953.888 1034 988.981 1058.19 997.159 1102.82H963.087C956.954 1074.2 935.83 1064.66 897.67 1064.66C848.947 1064.66 829.186 1090.22 829.186 1135.53C829.186 1177.78 848.947 1203.34 897.67 1203.34C931.4 1203.34 959.68 1196.52 966.835 1161.09H900.736V1130.08Z",[720,959,357,351],["data:image/webp;base64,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","data:image/webp;base64,UklGRvYEAABXRUJQVlA4WAoAAAAQAAAAWAAAVwAAQUxQSJgEAAAdCQVtGzmK0p/8GW8IEf2fAF6tJjs165VAVz0kcd4E9RR1AhxcgPBR4zuSJEuSbduaL/wxeuH1njNijDEjqz/nQxwAIfs3EgACgO7/iAmYgF/lP1T+Gn/3rRFESoEI+haI8BuAQsT1byT6UgKLiCEIMCRDQF9FUIQl0TJKahj9K7OvYAiLm3IdM2AM4BBlnweyKPNbbHESAjGLgXH4giq3L9O8EzYmIPQSFESfZcyLmn8hzogHUNzgpb0pPtpaQzKYGWsmBXR2X9PUYLbPCYl3kOI4cyoFRHZb91WpzT4I0tEaZxqYEI2F5FWWVbcB9FOMJLDhMAMN1m65i6heQsH5kEgSGqIrtKwOC6G9XlHIWey5aBluo4JBXG3BSGZphSVD1HpMOnijE47OJroBIwzOkhsWmMTzcVUKmba1XTbQbCqwLRyMEOYpwwlwDViyF9CFirF2KtgGKtGxh+CYSv2OSei2y05JEnFmxxhkhgDqKSHCfZl1EFg2SgYIEg5AzUDFLjwkMaqorSUwilwVZxukopqCl8Ke2QFUVxiWwB2am6uMWU4TBTqvI89al93ZFg7CkeRWhFlkaKiJnW1feVYgUXYXpuvL8AsFxnIqt1dMn2Ellt2QkVpafrkBFbL0zjK7D0Gb6pJOduSnRbwpmTZVXqoRHxEHcWEZOaP8pNDeCE4Yyw9exmaMZwUUF+W7MPoT8YqABUosr6CdM9AjghxKQFfoLnlZXgyEgl311e9nvneI/n0GJFEqbnAHy7orUlw3dO14Zs40PNlCDLEmm9wH78oKDVcJV4LmNGeoByBkBFh2pPGCtqztRJdQiB2aKWayJ6CwBUfeIa7lcq0TtwZIcoodGB6uzZBlT+xciGs0cbosIsKRhOLRCJllhZhF7ozuvr9eCsWQdJEeSEpQrN3vRt0B/d6f1N+0M4AsLyswijzsZKHKctwpb8jBox0WCBF1d9PFh8pQEE3/TCxvorF3PAFGq7voBqKPAAPoIjBQyF0FTV4y0nUdoSV9IoIUdQlmkGswDdoERLNcxZJZsQcozoKvkhQUQk75fQ0IsEMoQEdAeTAh5lXgHaiQgGhagsHsvEVDMRbKPgEzsKC76AzAyDUIY4NsYKimgczl0ZKhdXeW3CkUSpK0FsmqYWD4Tr7hMztDLtuuVEuQKALbRgF4qIYDEPJwQcaumDi4bTjCqpUWw9aJOIHPQQWKooCgvWEiuVOEDTINhdhTwewAK3KvvLAo0EzEGBZEkcjzUcrVG1ExTUQ6QQKUkyAfGAHBAsStsGtYHiQYBHaylM+04j72ZMhSCxDMnvmBtLGj1OtHMEJI0LQniRYoinxjW0Ube4mPTErIYpjZGYggU+h1fsib8QbJp4aQRLPfh8mzQxHm5sqPWZfa/KBrksSZ90w1EYCruO/siwglny1swdk5dIKBGGGX3W0BB6TPAlOQmRjnGImuWzfVRvLZ0ooROExCXMUfgQNM8fktqe8gY8K0grO1JTF8CWnNfEmw3EYEx2qy+KLhOEu9DUsubvODQSi+cMgg4IYEye3IF8+EURAwpOQbmVwv32T5D4BWUDggOAAAALAEAJ0BKlkAWAA+USiSRyOioaEg6ABwCglpAAAHdlV8vcae8m+nTp06dOnTfAAA/vyoAAAAAAAA","data:image/webp;base64,UklGRn4CAABXRUJQVlA4WAoAAAAQAAAALAAAKwAAQUxQSC0CAAAdX6AgABmG/o3ZX4mISPDVD7qxbceRpAdOxKf6P7KCMgFEjDzJrHGgFg/KgI9ZPmo0SgBLa6nAtmB6saDGzVxmcyCi/xOA/ylfoL/DDGaQgugmhhsk50y2Zr2BIWF2AjIbR6JrToIcPE9aa62mVxj+kIK4rNRaK0SXXAhL9AKmdW1bq3qB4U8xuQxitve+FaIzhGM8CYrBDWK9t4pzJ8uD19oKwtGjbtuoZxzj3VD3z3UKy3Kw9loIAHM4Ha1/e3vVcLpPrr6bAoAcl+HTx8eXwpKekleziQCE6H/pH983Yjkup+iIDAC7GOnLX18Ks0g8HgQGAG4Ow/rnt43Ei0Och5wVAAYvn/b99ceYBARh0EQAszjbO/kleVUFiAxAFga1QseUvKOiakYK8MRYdWRZFs9K1GpVXM+Og3hxebVWDIBmxcyCDJ5FREszImAyhVsCj2ZuDg51LACgKBRiGrRbcX42VVwsZvP9vdf2NhKcQiU7gNY6zg/Pd7n3plYnCjIDwNgaP748Oeu9tVbnEB0AXVujh5ef77S1/fM+Sjp4ALD3bvPLS/rF+pcvO4UlCgDVsm18enqcre9f/qB4fwH63tv408Phh1z2tzIv6eDOyLa9aowetRUKD0u4gFq3baTAIDNZUhKcK1rvTdVlgENK0V0ArXXrhWgC++UYBZdVa31tRnASYvTuCqax1FIULMF7wXWFWVXLTgYZcKvC1DAxROgmKCYiQAh/W/HfBABWUDggKgAAADADAJ0BKi0ALAA+USiRRiOioaEjiABwCglpAAAbgb0+DgAA/vyoAAAAAA=="]],[1159,"M1159.42 1203.33C1207.46 1203.33 1228.93 1176.08 1228.93 1134.17C1228.93 1092.26 1207.46 1065 1159.42 1065C1111.04 1065 1089.58 1092.26 1089.58 1134.17C1089.58 1176.08 1111.04 1203.33 1159.42 1203.33ZM1055.5 1134.17C1055.5 1079.31 1092.64 1034.34 1159.42 1034.34C1225.86 1034.34 1263 1079.31 1263 1134.17C1263 1189.02 1225.86 1234 1159.42 1234C1092.64 1234 1055.5 1189.02 1055.5 1134.17Z",[980,959,359,351],["data:image/webp;base64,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","data:image/webp;base64,UklGRm4EAABXRUJQVlA4WAoAAAAQAAAAWQAAVwAAQUxQSBAEAAAdCQVt2zCqUv6kz0Yhov8ToLexG+AcDN98S2DRdJNuW+PJtm1JkiRJkmr+M9YSQEQQALmpxYEBnPX6b50BwASkHzEBE/BT/jPrz0Dw5B8g6IcgAoIgSUAYfZmAKkAifycUTEBfJKmp5vyKAWisspK+RFD4hcjpCESMVNBIXyAhKwhKjRGwbQVTEF+YrKRgRRAgp0IAk9DdlFRjiBiCDFlkxSobvJfEhmXU3xBDiEd2AQ3DuleaOzg14zTDUVhdcV1Yp+TOSQJ0OsOgibKI7svKRtqtjv3ORBPjSAW0i7q9giRI3iEjxIjoKYgoGHJN0ReWzSDklklA5BRGJEKQlbEaL0kI7B2ygMQRakDeUokJG/cBtxbYcgsvozgVB1Ay3g05fZKHzVgHJk3ljo2KaTmLvsGCh3AmB5BHGEk0L5JGB0XQQHG1BWHgCQoorThpuSp4VkUlEBVbSnil5AkSG6ICNS8RRpJdgM0SbFOxKWRYBgh5mGgRrsFKVlyNdBAnGGARrJ3cxBloiJblUjl1FQ7PbplxLkcJUgOfExG8xKFVlgVmexTiDxukm2AwMJStXCgEuCuYDRF/XqThRWWYqeDd8QKQFltWiig/AIELC2NDgc5ypRCuChbD8ukkt7WsCRD8nJmwC5ITg5+yfGctZwJC5UKNmA4DAx8LEN+RsglELpQRBoIli/ZDgOC45DMSLPk5YgtCciDrY5m6M4SFgFy5EyQsGCSfzkMpMZyaVzAbpwZxpQlIEQQil87GcUHC+ZyJSREkZpckA6iihGMfQgDLKBDNC5IxcTvIWHxY5jdQTfTC5siVBaCxQhn5GZGUtGYkl65IJtl2OzB8XGbRdWJ8MFivgOHoogQxhh8QFKGNaFK4pk6WF6Ea0z4DqzLVYLFcGjAoC2o2RPinFlnEpFO39hIogrW/MCtIoD+k8NKiljPDwCvXRoH4bkJERgidiLCv4BL7jFXCepEVss5faDmQUggI4IqQ0uwMESZXDwS6trMSCKElgSQlZjvVhO1ydRCh8qJDIrmE4ZbMFseCKVpaL7OGTZUde0t2A1GynGfLYB/GKlWuL0gxbGFeFlYxNGZ2GIARKhC5QWQc3YwEWfBYQVMCEjBAKrecLDUcD60sZlgBY4D48NbSPUIaDRmLYkdFIGIwVMidpDfuGkAWROFknEYaK6giYXifBAOGYWokgkpg6V1FB429TwKERTVMDMEAqK65LhpA3DsNoKeGqShCcXk99ju3NxZmZGoaJgBd2XURy8HbmUv0TqcMEbD5KmiQxe1TWpYcqzgN30I5PsYXCKCAOCZDoLQCMdjwpa3gCgiJ4EgQFdm3EKbJIpiAQQVVfHMiK4cFDCKnih+grWggVjTED1EkgeW05EcqyH8YBFZQOCA4AAAAsAQAnQEqWgBYAD5RKJJHI6KhoSDoAHAKCWkAAAd2VXy9xp7yb6dOnTp06dN8AAD+/KgAAAAAAAA=","data:image/webp;base64,UklGRoQCAABXRUJQVlA4WAoAAAAQAAAALAAAKwAAQUxQSDQCAAAdZ6CobRuo5Y+4r2sDEREJPtm2QTfbHkeS81ffkej1gKJot6uaz0N7xCagEqBKgAmgqFBHq2lV9VrrTfcmIBM4kQHTGkWRQET/JwD/Uz5A5zAcAyAFncQQdgJTMtAJDJHGI6GMZqBjyUsMIp1ZrmVMR5glxiguqdWaL4gOuX61jl4AWJnm0uqRGIfYAB1g5W4udID7MGyarhC4cWX356S052TYeJ5zRVz5VJ/yhe5xuIrN/fyQETbXMtalEADmVRx0eV1qF69vNm6esgGAxEHKy+tL24Xr20tvcyUCEMLgnv7+OOUkm9ufvvirVgPA7guflk+vmTpe/XxziV1uCeA++PL+ZcnJdbL5YdNYHQEkiRiXh3cdk/JquxXLpACzuHGZDC6B5Cq+UTMAEOZcKjmBKfuBoUQAkkspKxhQQJzAcD4TjpNy53sQwbFSa+gPtRTCG1EFO9pVgnMOUDWSzbpJ1DHu59lYBEBnxcLVdugUTnfPdxfiGYBabr/d/rhukNgeXh8sBL83lsrf/XD5hXS2e/l0RzE6ALC50vrH261L4/LxdenDIABU62zh+setT+X500srG+8AwMo08dXNZujm5+c7Wq8PaV5q9teDT+Vpafv1F/EA3e+W3MkQkN9VXq2HBvtKdZoy8y9JR8jwTcRhzfNUM3dA18fNKrhDNNbHWgyAxBi/aHBYdcxTbg0uhBjFHQFRLrkQeheDdziRzIpq50Q841RVVQMgzuFMIhAY/yThPwlWUDggKgAAADADAJ0BKi0ALAA+USiRRiOioaEjiABwCglpAAAbgb0+DgAA/vyoAAAAAA=="]]];
