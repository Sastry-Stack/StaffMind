/**
 * The ONE way the app saves a server-generated file to disk (rule 12).
 *
 * Every export/download button routes through `saveBlobResponse`. Before this
 * existed the pattern was copy-pasted per call site, each with its own
 * hardcoded filename — so a CSV of accounts could land as `pipeline.csv`, and
 * the server's own `Content-Disposition` (which carries the dataset name AND
 * the UTC generation timestamp) was thrown away.
 */
import type { AxiosResponse } from 'axios';

/**
 * Pull the filename the server chose out of `Content-Disposition`.
 *
 * Handles both the plain `filename="x.csv"` form our exports router emits and
 * RFC 5987 `filename*=UTF-8''x.csv` (which wins when both are present, since
 * it is the one that can carry non-ASCII). Returns null when the header is
 * absent or unparseable so the caller can fall back to its own name.
 */
export function filenameFromResponse(resp: AxiosResponse): string | null {
  const raw = (resp.headers?.['content-disposition']
    ?? (resp.headers as Record<string, unknown> | undefined)?.['Content-Disposition']) as string | undefined;
  if (!raw) return null;

  const extended = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(raw);
  if (extended?.[1]) {
    try { return decodeURIComponent(extended[1].trim().replace(/^"|"$/g, '')); }
    catch { /* malformed percent-encoding — fall through to the plain form */ }
  }
  const plain = /filename="?([^";]+)"?/i.exec(raw);
  return plain?.[1]?.trim() || null;
}

/**
 * Save a blob response as a download.
 *
 * `fallbackName` is used only when the server sent no usable
 * `Content-Disposition` — the server's name is always preferred because it
 * carries the generation timestamp that makes two exports of the same list
 * distinguishable on disk.
 */
export function saveBlobResponse(resp: AxiosResponse<Blob>, fallbackName: string): void {
  const name = filenameFromResponse(resp) || fallbackName;
  const url = URL.createObjectURL(resp.data);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  // Firefox needs the anchor in the document for a programmatic click to fire.
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Revoked on the next tick: revoking synchronously can cancel the download
  // in Safari before it has read the object URL.
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/**
 * OPEN a blob response in a new tab, rather than saving it.
 *
 * A preview is not a download: the reviewer wants to look at the document, not
 * find it in Downloads afterwards and then delete it.
 *
 * It has to go through a blob at all because the API is authenticated with a
 * Bearer token, not a cookie — pointing `window.open` at the URL would send an
 * unauthenticated request and get a 401. So the file is fetched with the app's
 * own client and handed to the viewer as an object URL.
 *
 * Returns false when the browser blocked the popup, so the caller can say so
 * instead of appearing to do nothing.
 */
export function openBlobResponse(resp: AxiosResponse<Blob>): boolean {
  const url = URL.createObjectURL(resp.data);
  const win = window.open(url, '_blank', 'noopener');
  // Long delay, not the next tick: the new tab has to fetch the object URL
  // before it is revoked, and unlike a download that is not instantaneous.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
  return Boolean(win);
}

/** Read a Blob as text. `Blob.text()` is the one-liner every browser has, but
 *  jsdom does not implement it — so fall back to FileReader, which both have.
 *  Without the fallback this whole path is untestable. */
function blobText(blob: Blob): Promise<string> {
  if (typeof blob.text === 'function') return blob.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

/**
 * An API error arriving on a `responseType: 'blob'` request is itself a Blob,
 * so `formatApiError` sees `[object Blob]` instead of the server's message
 * ("This export matches 120,000 opportunities — more than the 50,000-row
 * limit…"). This reads the blob back into the JSON envelope the interceptors
 * expect, so the user sees the real refusal.
 */
export async function unpackBlobError(err: unknown): Promise<unknown> {
  const resp = (err as { response?: { data?: unknown } })?.response;
  const data = resp?.data;
  if (!(data instanceof Blob)) return err;
  try {
    const parsed = JSON.parse(await blobText(data));
    (resp as { data?: unknown }).data = parsed;
  } catch { /* not JSON (an HTML 502 page, say) — leave the error as it came */ }
  return err;
}
