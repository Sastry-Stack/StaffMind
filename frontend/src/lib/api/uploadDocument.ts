/**
 * The ONE document upload sequence (CLAUDE.md rule 12).
 *
 * Uploading a file is three calls and a cleanup, not one:
 *
 *   initiate   -> reserves a document row and returns a short-lived grant
 *   PUT        -> the bytes go STRAIGHT to storage, never through the api
 *                 client (so a 100 MB file never passes through our JSON
 *                 layer, and storage paths / SAS are never shown)
 *   complete   -> marks the row usable
 *   on failure -> abandon the never-completed stub, or it lingers forever as
 *                 a ghost "Uploading…" row that nobody can clear
 *
 * That sequence lived inside `AttachmentPanel`, which is fine while a panel is
 * the only way to attach a file. It stopped being the only way when an account
 * gained an MSA that is uploaded DURING create — at which point there is no
 * record to hang a panel on yet, because the account does not exist until the
 * form is submitted.
 *
 * Writing the sequence a second time there would have been a second
 * implementation of the same capability, and the half most likely to be left
 * out is the cleanup — the part nobody notices until the ghost rows pile up.
 * So it is extracted here and both callers use it.
 */
import { Documents, type DocumentEntityType, type UploadGrant } from '@/lib/api/endpoints';

/** Storage-side cap. Matched by the server; stated here so the refusal is
 *  immediate rather than after a 100 MB round trip. */
export const MAX_UPLOAD_BYTES = 100 * 1024 * 1024;

export class FileTooLargeError extends Error {
  constructor() {
    super('File exceeds the 100 MB limit');
    this.name = 'FileTooLargeError';
  }
}

/** PUT the file straight to storage with progress (never through the api client). */
export function putToStorage(
  grant: UploadGrant,
  file: File,
  onPct: (p: number) => void,
): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(grant.method || 'PUT', grant.url, true);
    Object.entries(grant.headers || {}).forEach(([k, v]) => xhr.setRequestHeader(k, v));
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onPct(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error(`Storage upload failed (${xhr.status})`));
    xhr.onerror = () => reject(new Error('Network error during upload'));
    xhr.send(file);
  });
}

/**
 * Attach one file to one record, end to end.
 *
 * Throws on failure, having already abandoned its own incomplete document —
 * so a caller only has to decide what to TELL the user, never what to clean
 * up. `FileTooLargeError` is thrown before anything is reserved.
 */
export async function uploadDocument({
  entityType,
  entityId,
  file,
  category = null,
  tags = [],
  onProgress,
}: {
  entityType: DocumentEntityType;
  entityId: string;
  file: File;
  category?: string | null;
  tags?: string[];
  onProgress?: (pct: number) => void;
}): Promise<void> {
  if (file.size > MAX_UPLOAD_BYTES) throw new FileTooLargeError();

  let createdId: string | null = null;
  try {
    const { document, upload } = await Documents.initiate({
      entity_type: entityType,
      entity_id: entityId,
      filename: file.name,
      content_type: file.type || 'application/octet-stream',
      size_bytes: file.size,
      category: category || null,
      tags,
    });
    createdId = document.id;
    await putToStorage(upload, file, (p) => onProgress?.(p));
    await Documents.complete(document.id);
  } catch (e) {
    // Best effort, and deliberately swallowed: the caller needs the ORIGINAL
    // failure, not whatever went wrong while tidying up after it.
    if (createdId) {
      try {
        await Documents.remove(createdId);
      } catch {
        /* best effort */
      }
    }
    throw e;
  }
}
