"use client";

import React, { type FormEvent, useEffect, useRef, useState } from "react";
import { control } from "./api";
import styles from "./support-requests.module.css";

const statusLabel = {
  open: "접수됨",
  in_progress: "처리 중",
  resolved: "처리 완료",
};

type Request = {
  id: string;
  message: string;
  replies: string[];
  status: keyof typeof statusLabel;
  createdAt: string;
};

const path = "/v1/support/requests";

export function SupportRequests() {
  const [requests, setRequests] = useState<Request[] | null>(null);
  const [message, setMessage] = useState("");
  const [load, setLoad] = useState(0);
  const [loadFailed, setLoadFailed] = useState(false);
  const [expired, setExpired] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const pending = useRef(false);
  const unconfirmed = useRef(new Map<string, string>());

  useEffect(() => {
    const controller = new AbortController();
    fetch(control() + path, { credentials: "include", signal: controller.signal })
      .then(async (response) => {
        if (response.status === 401) {
          if (!controller.signal.aborted) setExpired(true);
          return;
        }
        if (!response.ok) throw new Error("Support request list unavailable");
        const items: Request[] = await response.json();
        if (!controller.signal.aborted) setRequests(items);
      })
      .catch(() => {
        if (!controller.signal.aborted) setLoadFailed(true);
      });
    return () => controller.abort();
  }, [load]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body = message.trim();
    if (!body || pending.current || expired || requests === null) return;
    pending.current = true;
    setSubmitting(true);
    setSubmitError("");
    try {
      const requestId = unconfirmed.current.get(body) ?? crypto.randomUUID();
      unconfirmed.current.set(body, requestId);
      const response = await fetch(control() + path, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: body, requestId }),
      });
      if (response.status === 401) {
        setExpired(true);
        return;
      }
      if (response.status === 429) {
        setSubmitError("오늘 보낼 수 있는 문의를 모두 보냈어요. 내일 다시 보내주세요.");
        return;
      }
      if (!response.ok) throw new Error("Support request failed");
      const saved: Request = await response.json();
      unconfirmed.current.delete(body);
      setRequests((previous) => [saved, ...(previous ?? []).filter((item) => item.id !== saved.id)]);
      setMessage("");
    } catch {
      setSubmitError("접수를 확인하지 못했어요. 다시 시도해 주세요.");
    } finally {
      pending.current = false;
      setSubmitting(false);
    }
  }

  return (
    <section className={styles.section} aria-labelledby="support-requests-title">
      <h2 id="support-requests-title">고객지원</h2>
      {expired ? (
        <p className="g-account-error" role="alert">로그인이 풀렸어요. 다시 로그인해 주세요.</p>
      ) : loadFailed ? (
        <>
          <p className="g-account-error" role="alert">지원 요청을 불러오지 못했어요.</p>
          <button className="g-btn g-btn--md" type="button" onClick={() => {
            setLoadFailed(false);
            setLoad((value) => value + 1);
          }}>다시 불러오기</button>
        </>
      ) : requests === null ? (
        <p role="status">지원 요청을 불러오고 있어요.</p>
      ) : (
        <>
          <form className={styles.form} onSubmit={submit}>
            <label htmlFor="support-requests-message">문의 내용</label>
            <textarea
              id="support-requests-message"
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              maxLength={2000}
              rows={4}
              required
              disabled={submitting}
            />
            <button className="g-btn g-btn--md g-btn--primary" disabled={submitting || !message.trim()}>
              {submitting ? "접수 중…" : "문의 접수하기"}
            </button>
            {submitError && <p className="g-account-error" role="alert">{submitError}</p>}
          </form>
          <h3>내 지원 요청</h3>
          {requests.length === 0 ? (
            <p role="status">접수한 지원 요청이 없어요.</p>
          ) : (
            <ul className={styles.requests}>
              {requests.map((item) => (
                <li key={item.id}>
                  <small>{statusLabel[item.status]} · <time dateTime={item.createdAt}>
                    {new Date(item.createdAt).toLocaleDateString("ko-KR", { timeZone: "Asia/Seoul" })}
                  </time></small>
                  <p>{item.message}</p>
                  {item.replies.map((reply, index) => (
                    <div key={index}>
                      <strong>고객지원 답변</strong>
                      <p>{reply}</p>
                    </div>
                  ))}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
