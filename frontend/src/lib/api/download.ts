import type { AxiosResponse } from 'axios';

export function filenameFromResponse(resp: AxiosResponse): string | null {
  const raw = (resp.headers?.['content-disposition']
    ?? (resp.headers as Record<string, unknown> | undefined)?.['Content-Disposition']) as string | undefined;
  if (!raw) return null;

  const extended = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(raw);
  if (extended?.[1]) {
    try { return decodeURIComponent(extended[1].trim().replace(/^"|"$/g, '')); }
    catch { }
  }
  const plain = /filename="?([^";]+)"?/i.exec(raw);
  return plain?.[1]?.trim() || null;
}

export function saveBlobResponse(resp: AxiosResponse<Blob>, fallbackName: string): void {
  const name = filenameFromResponse(resp) || fallbackName;
  const url = URL.createObjectURL(resp.data);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function openBlobResponse(resp: AxiosResponse<Blob>): boolean {
  const url = URL.createObjectURL(resp.data);
  const win = window.open(url, '_blank', 'noopener');
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
  return Boolean(win);
}

function blobText(blob: Blob): Promise<string> {
  if (typeof blob.text === 'function') return blob.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

export async function unpackBlobError(err: unknown): Promise<unknown> {
  const resp = (err as { response?: { data?: unknown } })?.response;
  const data = resp?.data;
  if (!(data instanceof Blob)) return err;
  try {
    const parsed = JSON.parse(await blobText(data));
    (resp as { data?: unknown }).data = parsed;
  } catch { }
  return err;
}
