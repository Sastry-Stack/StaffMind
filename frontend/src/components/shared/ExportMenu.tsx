import { useState } from 'react';
import { Download, FileSpreadsheet, FileText, FileType, Loader2, type LucideIcon } from 'lucide-react';
import { toast } from 'sonner';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem,
} from '@/components/ui/dropdown-menu';
import { Exports, type ExportDataset, type ExportFormat } from '@/lib/api/endpoints';
import { saveBlobResponse, unpackBlobError } from '@/lib/api/download';
import { formatApiError } from '@/lib/api/formatError';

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
  dataset: ExportDataset;
  params: Record<string, unknown>;
  formats?: ExportFormat[];
  noun?: string;
  count?: number | null;
  disabled?: boolean;
  disabledReason?: string | null;
  iconOnly?: boolean;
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
