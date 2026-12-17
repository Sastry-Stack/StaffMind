import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { Toaster } from 'sonner';
import { ExportMenu } from './ExportMenu';
import { Exports } from '@/lib/api/endpoints';

vi.mock('@/lib/api/endpoints', () => ({
  Exports: { dataset: vi.fn() },
}));

vi.setConfig({ testTimeout: 20_000 });

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  if (!('PointerEvent' in window)) {
    (window as unknown as { PointerEvent: unknown }).PointerEvent = MouseEvent;
  }
});

const okResponse = () => ({
  headers: { 'content-disposition': 'attachment; filename="accounts-20260728T114600Z.csv"' },
  data: new Blob(['a,b\n1,2']),
});

describe('ExportMenu', () => {
  beforeEach(() => {
    vi.stubGlobal('URL', { ...URL, createObjectURL: () => 'blob:stub', revokeObjectURL: () => {} });
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    vi.mocked(Exports.dataset).mockReset();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const open = async () => {
    fireEvent.pointerDown(
      screen.getByRole('button', { name: /export/i }),
      { button: 0, ctrlKey: false, pointerType: 'mouse' },
    );
    await screen.findByText(/CSV/);
  };

  it('offers CSV and Excel by default, and no PDF (a 20-column list is unreadable on A4)', async () => {
    render(<ExportMenu dataset="accounts" params={{}} />);
    await open();
    expect(screen.getByText(/CSV/)).toBeInTheDocument();
    expect(screen.getByText(/Excel/)).toBeInTheDocument();
    expect(screen.queryByText(/PDF/)).not.toBeInTheDocument();
  });

  it('requests the chosen dataset and format from the SERVER with the live filters', async () => {
    vi.mocked(Exports.dataset).mockResolvedValue(okResponse() as never);
    const params = { status: 'prospect', owner_user_id: 'u-1', columns: 'name,account_status' };
    render(<><Toaster /><ExportMenu dataset="accounts" params={params} /></>);
    await open();
    fireEvent.click(screen.getByText(/Excel/));

    await waitFor(() =>
      expect(Exports.dataset).toHaveBeenCalledWith('accounts', 'xlsx', params),
    );
  });

  it('saves the file under the name the server chose', async () => {
    vi.mocked(Exports.dataset).mockResolvedValue(okResponse() as never);
    const names: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) { names.push(this.download); });

    render(<><Toaster /><ExportMenu dataset="accounts" params={{}} /></>);
    await open();
    fireEvent.click(screen.getByText(/CSV/));

    await waitFor(() => expect(names).toEqual(['accounts-20260728T114600Z.csv']));
  });

  it("surfaces the server's refusal text when the export is too large", async () => {
    const message = 'This export matches 120,000 opportunities — more than the 50,000-row limit for a single file.';
    vi.mocked(Exports.dataset).mockRejectedValue({
      response: { status: 422, data: new Blob([JSON.stringify({ error: { message } })]) },
    } as never);

    render(<><Toaster /><ExportMenu dataset="opportunities" params={{}} /></>);
    await open();
    fireEvent.click(screen.getByText(/CSV/));

    expect(await screen.findByText(/50,000-row limit/)).toBeInTheDocument();
  });

  it('is disabled, with the reason, when the view cannot be exported faithfully', () => {
    const reason = 'Turn off "Needs you now" to export — that chip is applied in the browser.';
    render(<ExportMenu dataset="leads" params={{}} disabled disabledReason={reason} />);
    const btn = screen.getByRole('button', { name: /export/i });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', reason);
  });

  it('renders the formats it is told to, including PDF for compact tables', async () => {
    render(<ExportMenu dataset="revenue-attainment" params={{}} formats={['csv', 'xlsx', 'pdf']} />);
    await open();
    expect(screen.getByText(/PDF/)).toBeInTheDocument();
  });
});
