import { useEffect, useRef, useState } from "react";
import { Landing } from "@grigo/renderer";
import { photoRestoreIssue } from "./held-photos";
import {
  DRAFT_CHANGED, detailOf, ownerUrl, publication, publish, releaseHistory, releasePreview, statusOf,
  type HistoryEntry,
} from "./api";
import { publishFailure } from "./release";
import { PUBLISH_BLOCKS } from "./talk";
import "./release-history.css";

type Preview = Awaited<ReturnType<typeof releasePreview>> & { entry: HistoryEntry };
type DraftReference = {jobId: string; revision: number; version: number};

export function ReleaseHistory({ site, onBack, onExpired, onBusy, onRestored, prepareDraft, locked }: {
  locked: boolean;
  site: string;
  onBack: () => void;
  onExpired: () => void;
  onBusy: (busy: boolean) => void;
  prepareDraft: () => Promise<DraftReference | false | undefined>;
  onRestored: (url: string, hash: string, requestId: string) => void;
}) {
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [live, setLive] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [page, setPage] = useState(0);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState<{generation: number; url: string}>();
  const [retry, setRetry] = useState<{key: string; draft?: DraftReference}>();
  const current = useRef(0);
  const first = entries[0];

  function clearPreview() {
    setPreview(undefined);
    setConfirming(false);
    setRetry(undefined);
    setPage(0);
  }

  async function load(message = "") {
    const id = ++current.current;
    setBusy(true);
    clearPreview();
    setError(message);
    setEntries([]);
    setLive(false);
    try {
      const [history, state] = await Promise.all([releaseHistory(site), publication(site)]);
      if (id !== current.current) return;
      setEntries(history);
      setLive(state.status === "live");
    } catch (e) {
      if (id !== current.current) return;
      if (statusOf(e) === 401) return onExpired();
      setError(statusOf(e) === 403 ? "이 사이트의 공개 이력을 볼 권한이 없어요." :
        "공개 이력을 불러오지 못했어요. 다시 확인해 주세요.");
    } finally {
      if (id === current.current) setBusy(false);
    }
  }

  useEffect(() => {
    void load();
    return () => { current.current++; };
  }, [site]);

  async function show(entry: HistoryEntry) {
    const id = ++current.current;
    setBusy(true);
    setError("");
    setSuccess(undefined);
    try {
      const snapshot = await releasePreview(site, entry);
      if (id === current.current) setPreview({ ...snapshot, entry });
    } catch (e) {
      if (id !== current.current) return;
      if (statusOf(e) === 401) return onExpired();
      if (statusOf(e) === 403 || statusOf(e) === 409 || statusOf(e) === 404)
        return load("버전을 확인할 수 없어요. 최신 이력을 다시 확인해 주세요.");
      setError("미리보기를 불러오지 못했어요. 다시 눌러 주세요.");
    } finally {
      if (id === current.current) setBusy(false);
    }
  }

  async function restore() {
    // An unresolved restore owns the parent lock; only that request may retry.
    if (!preview || busy || !live || (locked && !retry)) return;
    const id = ++current.current;
    const key = retry?.key ?? crypto.randomUUID();
    const target = preview.entry;
    let sent = false;
    let uncertain = false;
    setBusy(true);
    onBusy(true);
    setError("");
    try {
      const draft = retry ? retry.draft : await prepareDraft();
      if (id !== current.current) return;
      if (draft === false) {
        setError("초안을 먼저 저장하고 다시 확인해 주세요.");
        return;
      }
      setRetry({key, draft});
      sent = true;
      const result = await publish(site, {
        draft,
        expectedGeneration: first.generation,
        targetGeneration: target.generation,
        targetHash: target.specHash,
      }, key);
      if (id !== current.current) return;
      if (result.status === "failed")
        return load(result.errorCode === "LINK_TARGET_CHANGED"
          ? publishFailure(result, true)
          : "복원하지 못했어요. 기존 공개본은 유지돼요.");
      if (result.status !== "live") {
        uncertain = true;
        setError("복원 처리 중이에요. 같은 요청으로 결과를 다시 확인해 주세요.");
        return;
      }
      onRestored(result.publicUrl, target.mainSpecHash ?? target.specHash, result.requestId);
      setSuccess({ generation: first.generation + 1, url: result.publicUrl });
      await load();
    } catch (e) {
      if (id !== current.current) return;
      const status = statusOf(e);
      if (status === 401) return onExpired();
      if (!sent) {
        setError("초안을 확인하지 못했어요. 다시 확인해 주세요.");
        return;
      }
      if (status === 501) return load("이 환경에서는 복원할 수 없어요.");
      // 사진 검사는 복원 접수 전에 끝난다. 일반 5xx와 달리 결과를 다시 조회할 필요가 없다.
      const photo = status && photoRestoreIssue(status, detailOf(e));
      if (photo) {
        setRetry(undefined);
        setConfirming(false);
        setError(status === 503
          ? "공용 사진의 승인 상태를 확인할 수 없어 복원하지 않았어요. 잠시 후 다시 시도해 주세요."
          : photo.message);
        return;
      }
      if (status === 503 && detailOf(e) === "Publishing is paused by operators")
        return load("게시가 일시 중지되어 복원하지 못했어요. 게시가 재개된 뒤 다시 시도해 주세요.");
      const detail = detailOf(e);
      if ((status === 409 || status === 422) && Object.hasOwn(PUBLISH_BLOCKS, detail))
        return load(PUBLISH_BLOCKS[detail]);
      if (status === 409 && detail === DRAFT_CHANGED)
        return load("다른 창에서 초안을 변경했어요. 새로고침하고 초안을 확인해 주세요.");
      if (status === 409) return load("공개 상태가 바뀌어 복원하지 못했어요. 최신 이력을 확인해 주세요.");
      if (status && status < 500) return load("복원할 수 없어요. 권한과 공개 상태를 확인해 주세요.");
      uncertain = true;
      setError("복원 결과를 확인하지 못했어요. 같은 요청으로 다시 확인해 주세요.");
    } finally {
      // Keep the draft and the original request together until the result is known.
      onBusy(uncertain);
      if (id === current.current) setBusy(false);
    }
  }

  return (
    <section className="g-history" aria-label="공개 이력">
      <header>
        <button className="g-btn" disabled={busy || !!retry} onClick={() => {
          if (preview) {
            clearPreview();
            setError("");
          } else onBack();
        }}>{preview ? "목록으로" : "분석으로"}</button>
        <h1>{preview ? preview.entry.generation + "번 버전 미리보기" : "공개 이력"}</h1>
        {!preview && <button className="g-btn" disabled={busy} onClick={() => {
          setSuccess(undefined);
          void load();
        }}>다시 확인</button>}
      </header>
      {busy && <p role="status">{confirming ? "복원 결과를 확인하고 있어요." : "불러오고 있어요."}</p>}
      {error && <p role="alert">{error}</p>}
      {success && <p role="status">
        {success.generation}번 버전으로 복원했어요.{" "}
        <a href={ownerUrl(success.url)} target="_blank" rel="noreferrer">공개 사이트 보기</a>
      </p>}
      {!preview ? (
        <>
          {!busy && !error && !first && <p>아직 공개한 버전이 없어요.</p>}
          {first && !live && <p>현재 공개를 내린 상태예요. 다시 공개한 뒤 복원할 수 있어요.</p>}
          <ol>
            {entries.map((entry, index) => (
              <li key={entry.generation}>
                <div>
                  <strong>{entry.generation}번 버전</strong>
                  {!index && <span>{live ? "현재 공개 중" : "마지막 공개본"}</span>}
                  {entry.restoredFrom != null && <small>{entry.restoredFrom}번 버전에서 복원</small>}
                </div>
                <button className="g-btn" disabled={busy} onClick={() => show(entry)}
                  aria-label={entry.generation + "번 버전 미리보기"}>미리보기</button>
              </li>
            ))}
          </ol>
        </>
      ) : (
        <>
          <p>미리보기만으로 공개 화면은 바뀌지 않아요.</p>
          {live && preview.entry.generation < first.generation && (
            <div className="g-history-approval">
              {confirming ? (
                <>
                  <p>현재 {first.generation}번 대신 {preview.entry.generation}번의 모든 페이지를 같은 주소에 새 버전으로 공개할까요? 편집 중인 초안과 접수 기록은 유지돼요. 다음 공개에는 초안의 내용이 반영돼요.</p>
                  <button className="g-btn" disabled={busy || !!retry} onClick={() => {
                    setConfirming(false);
                    setError("");
                  }}>취소</button>
                  <button className="g-btn g-btn--primary" disabled={busy || (locked && !retry)} onClick={restore}>
                    {retry ? "같은 요청 다시 확인" : "복원 승인"}
                  </button>
                </>
              ) : (
                <button className="g-btn g-btn--primary" disabled={locked} onClick={() => setConfirming(true)}>
                  이 버전으로 복원
                </button>
              )}
            </div>
          )}
          {preview.pages.length > 0 && (
            <select aria-label="미리 볼 페이지" value={page} onChange={e => setPage(Number(e.target.value))}>
              <option value={0}>메인 페이지</option>
              {preview.pages.map((item, i) => <option key={item.path} value={i + 1}>{item.title}</option>)}
            </select>
          )}
          <div className="g-history-preview" inert>
            <Landing key={page} spec={page ? preview.pages[page - 1].spec : preview.spec} />
          </div>
        </>
      )}
    </section>
  );
}

