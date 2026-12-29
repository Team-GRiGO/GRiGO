"use client";
import { Shell } from "./shell";
import { Broken } from "./status";

// layout까지 그리지 못했을 때 대신 나온다.
export default function GlobalError() {
  return (
    <Shell>
      <Broken />
    </Shell>
  );
}
