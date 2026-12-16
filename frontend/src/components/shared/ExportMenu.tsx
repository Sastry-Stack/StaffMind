/**
 * ExportMenu — the ONE export control in the product (rule 12).
 *
 * Every "Export" affordance (entity grids, Revenue Attainment, reports) renders
 * this. It never builds a file in the browser: it asks the server for the
 * dataset in the chosen format and saves what comes back. That matters for
 * more than tidiness —
 *
 *   * the server renders real XLSX/PDF, which the browser cannot without
 *     shipping a spreadsheet library;
 *   * the download is AUDITED server-side (R-12, the insider-exfiltration
 *     control) — a file assembled client-side leaves no record;
 *   * the rows come back already scoped by Iron Rule 4, in ONE request rather
 *     than a page-by-page sweep.
 *
 * The caller supplies `params` — the exact filters currently on screen — so the
 * file always matches the view it was launched from.
 */
import { useState } from 'react';
import { Download, FileSpreadsheet, FileText, FileType, Loader2, type LucideIcon } from 'lucide-react';
import { toast } from 'sonner';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem,
} from '@/components/ui/dropdown-menu';
import { Exports, type ExportDataset, type ExportFormat } from '@/lib/api/endpoints';
import { saveBlobResponse, unpackBlobError } from '@/lib/api/download';
import { formatApiError } from '@/lib/api/formatError';

/** Shared with EntityGrid's own toolbar buttons so the control never looks
 *  bolted on. (Those buttons are hand-rolled, not the shadcn `Button`.) */
export const TOOLBAR_BUTTON_CLASS =
  'inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm font-medium hover:bg-accent disabled:opacity-50';

const FORMAT_LABEL: Record<ExportFormat, string> = {
  csv: 'CSV (.csv)',
  xlsx: 'Excel (.xlsx)',
  pdf: 'PDF (.pdf)',
};

const FORMAT_ICON: Record<ExportFormat, typeof FileText> = {
  csv: FileText,
  xlsx: FileSpreadsheet,
  pdf: FileType,
};

export interface ExportMenuProps {
  /** Backend dataset key — the export route mirrors the list route of the
   *  same name (`/api/v1/exports/{dataset}.{fmt}`). */
  dataset: ExportDataset;
  /** The filters currently in force. Sent verbatim; `undefined` values are
   *  dropped by axios, so an unset filter is simply absent. */
  params: Record<string, unknown>;
  /** Offered formats, in menu order. PDF is off by default — a twenty-column
   *  list is unreadable on A4, while a compact analytics table is fine. */
  formats?: ExportFormat[];
  /** Plural noun for the toasts ("142 accounts exported"). */
  noun?: string;
  /** Row count shown on screen, used only for the success toast. Omit when
   *  the caller does not know it — the toast then just confirms the download. */
  count?: number | null;
  disabled?: boolean;
  /** Why the button is disabled — shown as its tooltip. An export the server
   *  cannot reproduce faithfully is refused up front and explained, never
   *  silently swapped for a different set of rows. */
  disabledReason?: string | null;
  /** Compact icon-only trigger, for dense toolbars. */
  iconOnly?: boolean;
  /** Trigger icon. Defaults to the download glyph; the Staffing screens pass
   *  the Upload tray icon (their spec: export = up, import = down). Visual only. */
  icon?: LucideIcon;
}

export function ExportMenu({
  dataset,
  params,
  formats = ['csv', 'xlsx'],
  noun = 'rows',
  count = null,
  disabled = false,
  disabledReason = null,
  iconOnly = false,
  icon: TriggerIcon = Download,
}: ExportMenuProps) {
  const [busy, setBusy] = useState<ExportFormat | null>(null);

  const run = async (fmt: ExportFormat) => {
    setBusy(fmt);
    try {
      const resp = await Exports.dataset(dataset, fmt, params);
      saveBlobResponse(resp, `${dataset}.${fmt}`);
      toast.success(
        count === null || count === undefined
          ? `${noun.charAt(0).toUpperCase()}${noun.slice(1)} exported`
          : `${count.toLocaleString()} ${noun} exported`,
      );
    } catch (err) {
      // A blob-typed request returns errors AS blobs; unpack so the user sees
      // the server's actual sentence (e.g. the row-limit refusal), not
      // "[object Blob]".
      toast.error(formatApiError(await unpackBlobError(err), 'Export failed'));
    } finally {
      setBusy(null);
    }
  };

  const pending = busy !== null;

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          disabled={disabled || pending}
          aria-label="Export"
          title={disabledReason || 'Export what this view shows'}
          className={
            iconOnly
              ? 'inline-flex h-9 w-9 items-center justify-center rounded-lg border border-border text-muted-foreground hover:bg-accent disabled:opacity-50'
              : TOOLBAR_BUTTON_CLASS
          }
        >
          {pending
            ? <Loader2 className="h-4 w-4 animate-spin" />
            : <TriggerIcon className="h-4 w-4" />}
          {!iconOnly && (pending ? 'Exporting…' : 'Export')}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-52">
        {formats.map((fmt) => {
          const Icon = FORMAT_ICON[fmt];
          return (
            <DropdownMenuItem
              key={fmt}
              disabled={pending}
              onSelect={(e) => { e.preventDefault(); void run(fmt); }}
            >
              <Icon className="mr-2 h-4 w-4" />
              {FORMAT_LABEL[fmt]}
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export default ExportMenu;
