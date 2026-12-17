import { Documents, type DocumentEntityType, type UploadGrant } from '@/lib/api/endpoints';

export const MAX_UPLOAD_BYTES = 100 * 1024 * 1024;

export class FileTooLargeError extends Error {
  constructor() {
    super('File exceeds the 100 MB limit');
    this.name = 'FileTooLargeError';
  }
}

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
    if (createdId) {
      try {
        await Documents.remove(createdId);
      } catch {
      }
    }
    throw e;
  }
}
