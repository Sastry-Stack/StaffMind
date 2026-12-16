/**
 * The shared blob-saver. Small surface, but it is the last step of every
 * export — a bug here means the user gets a file with the wrong name, or no
 * file at all, after the server did all the work.
 *
 * What is pinned:
 *   * the SERVER's filename wins over the caller's fallback (it carries the
 *     UTC generation timestamp, so two exports of the same list don't
 *     overwrite each other on disk);
 *   * RFC 5987 `filename*` beats the plain form when both are present;
 *   * a blob-typed error is unpacked back into JSON, so the user reads the
 *     server's actual refusal instead of "[object Blob]".
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import type { AxiosResponse } from 'axios';
import { filenameFromResponse, saveBlobResponse, unpackBlobError } from './download';

const resp = (headers: Record<string, string>, data = new Blob(['x'])) =>
  ({ headers, data } as unknown as AxiosResponse<Blob>);

describe('filenameFromResponse', () => {
  it('reads the plain filename form the exports router emits', () => {
    expect(
      filenameFromResponse(resp({ 'content-disposition': 'attachment; filename="accounts-20260728T114600Z.csv"' })),
    ).toBe('accounts-20260728T114600Z.csv');
  });

  it('prefers the RFC 5987 extended form when both are present', () => {
    expect(
      filenameFromResponse(resp({
        'content-disposition': "attachment; filename=\"fallback.csv\"; filename*=UTF-8''r%C3%A9sum%C3%A9.csv",
      })),
    ).toBe('résumé.csv');
  });

  it('is case-insensitive about the header name', () => {
    expect(
      filenameFromResponse(resp({ 'Content-Disposition': 'attachment; filename="a.xlsx"' })),
    ).toBe('a.xlsx');
  });

  it('returns null when the header is missing so the caller can fall back', () => {
    expect(filenameFromResponse(resp({}))).toBeNull();
  });

  it('falls back to the plain form when the extended one is malformed', () => {
    expect(
      filenameFromResponse(resp({
        'content-disposition': "attachment; filename=\"ok.csv\"; filename*=UTF-8''%E0%A4%A",
      })),
    ).toBe('ok.csv');
  });
});

describe('saveBlobResponse', () => {
  let clicked: string[];

  beforeEach(() => {
    clicked = [];
    // saveBlobResponse defers revokeObjectURL to the next tick (deliberately —
    // Safari cancels the download otherwise). Under real timers that callback
    // fires AFTER afterEach has restored the real URL object, and jsdom has no
    // revokeObjectURL — so it threw an UNCAUGHT exception outside the test.
    // Every assertion still passed, but the run exited non-zero. Fake timers let
    // afterEach flush the callback while the stub is still installed.
    vi.useFakeTimers();
    vi.stubGlobal('URL', {
      ...URL,
      createObjectURL: () => 'blob:stub',
      revokeObjectURL: () => {},
    });
    // Capture the download name without actually navigating.
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this.download);
    });
  });

  afterEach(() => {
    // Flush the deferred revoke BEFORE unstubbing — order matters here.
    vi.runAllTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("uses the server's timestamped filename, not the caller's fallback", () => {
    saveBlobResponse(
      resp({ 'content-disposition': 'attachment; filename="leads-20260728T114600Z.csv"' }),
      'leads.csv',
    );
    expect(clicked).toEqual(['leads-20260728T114600Z.csv']);
  });

  it('falls back to the supplied name when the server sent no disposition', () => {
    saveBlobResponse(resp({}), 'leads.csv');
    expect(clicked).toEqual(['leads.csv']);
  });

  it('removes the temporary anchor it appended', () => {
    saveBlobResponse(resp({}), 'x.csv');
    expect(document.querySelectorAll('a[download]')).toHaveLength(0);
  });
});

describe('unpackBlobError', () => {
  it("reads a blob error body back into JSON so the server's message survives", async () => {
    const message = 'This export matches 120,000 opportunities — more than the 50,000-row limit.';
    const err = {
      response: { data: new Blob([JSON.stringify({ error: { message } } )]) },
    };
    const out = (await unpackBlobError(err)) as { response: { data: { error: { message: string } } } };
    expect(out.response.data.error.message).toBe(message);
  });

  it('leaves a non-blob error untouched', async () => {
    const err = { response: { data: { error: { message: 'plain' } } } };
    expect(await unpackBlobError(err)).toBe(err);
  });

  it('leaves a non-JSON blob body alone rather than throwing', async () => {
    const err = { response: { data: new Blob(['<html>502</html>']) } };
    const out = (await unpackBlobError(err)) as { response: { data: unknown } };
    expect(out.response.data).toBeInstanceOf(Blob);
  });
});
