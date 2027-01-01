"use client";

import { useEffect, useState } from "react";
import "./trial-address.css";

export function TrialAddress({
  api,
  site,
  color,
}: {
  api: string;
  site: string;
  color?: string;
}) {
  const [locationInfo, display] = useState<{
    address: string;
    showMap: boolean;
  }>();
  const [failed, report] = useState(false);
  useEffect(() => {
    if (new URLSearchParams(location.search).get("connections") !== "trial")
      return;
    const controller = new AbortController();
    fetch(
      api + "/sites/" + encodeURIComponent(site) + "/trial-connections/address",
      {
        cache: "no-store",
        signal: controller.signal,
      },
    )
      .then(async (r) => {
        if (!r.ok) throw Error();
        const v = await r.json();
        if (!controller.signal.aborted) display(v);
      })
      .catch(() => {
        if (!controller.signal.aborted) report(true);
      });
    return () => controller.abort();
  }, [site, api]);
  if (!locationInfo && !failed) return null;
  return (
    <section className="g-trial-location" aria-label="찾아오는 길 시험">
      <h2>
        찾아오는 길 <small>테스트</small>
      </h2>
      {locationInfo?.showMap && (
        <svg viewBox="0 0 480 136" role="img" aria-label="시험용 약도">
          <rect width="480" height="136" fill="#e8eeec" />
          <path d="M0 0H106V58H0ZM372 40H480V136H354Z" fill="#cce7bc" />
          <g stroke="#fff" fill="none">
            <path
              d="M104 0V136 M189 0V98 M374 0L337 136 M0 31H480 M0 103H480"
              strokeWidth="10"
            />
            <path d="M0 70H480 M275 0V136" strokeWidth="20" />
          </g>
          <path
            d="M5 70H275"
            stroke="#124735"
            fill="none"
            strokeWidth="4"
            strokeDasharray="7,5"
          />
          <path
            d="M275 72Q254 53 254 40A21 21 0 1 1 296 40Q296 53 275 72Z"
            fill="#143c34"
          />
          <circle
            cx="275"
            cy="40"
            r="8"
            fill={color || "#fff"}
            stroke="#fff"
            strokeWidth="2"
          />
          <text x="15" y="126" fontSize="14" fill="#29493d">
            시험용 약도
          </text>
        </svg>
      )}
      <p>
        {locationInfo ? locationInfo.address : "시험 주소를 확인할 수 없어요."}
      </p>
    </section>
  );
}
