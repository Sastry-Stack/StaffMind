/**
 * The roles behind one OPPORTUNITY bar of the Pipeline-by-stage funnel
 * (2026-12-09). The bar counts open positions IN ROLES at that stage, so this
 * lists those roles - one row each, with that role's open positions - and the
 * rows add up to the bar. Opening whole opportunities instead showed another
 * role's stage and seats, and the list never matched the bar.
 *
 * Rows, totals and money are the server's (`GET /staffing/ramp/pipeline/roles`,
 * the same gather as the funnel); this prints them. Paged on the server.
 */
import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { useRemoteData } from '@/lib/api/useRemoteData';
import {
  Staffing, type StaffingPipelineRoleRow, type StaffingPipelineRoleStage, type StaffingPipelineRoles,
} from '@/lib/api/endpoints';
import { fmtMoney } from '@/components/staffing/staffingMoney';
import { cn } from '@/lib/utils';

const PAGE_SIZE = 25;

/** A role's projected money in the one unit its type earns in. */
export const projectedFor = (r: StaffingPipelineRoleRow): string => {
  if (r.staffing_type === 'full_time') return r.projected_hiring_fees != null ? `${fmtMoney(r.projected_hiring_fees)} fees` : '—';
  if (r.staffing_type === 'sow_package') return r.projected_sow_profit != null ? `${fmtMoney(r.projected_sow_profit)} SOW` : '—';
  return r.projected_weekly_gp != null ? `${fmtMoney(r.projected_weekly_gp)}/wk` : '—';
};

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

export const PipelineRolesSheet = ({ stage, staffingType, onClose }: {
  stage: StaffingPipelineRoleStage | null;
  staffingType: string | null;
  onClose: () => void;
}) => {
  const [page, setPage] = useState(1);
  useEffect(() => { setPage(1); }, [stage, staffingType]);
  const state = useRemoteData<StaffingPipelineRoles>(
    ['staffing', 'ramp', 'pipeline-roles', stage ?? '', staffingType ?? '', page],
    () => Staffing.rampPipelineRoles({ stage: stage as StaffingPipelineRoleStage, staffing_type: staffingType, page, page_size: PAGE_SIZE }),
    { enabled: !!stage, isEmpty: () => false, keepPrevious: true },
  );
  const d = state.status === 'ok' || state.status === 'partial' ? state.data : null;
  const pages = d ? Math.max(1, Math.ceil(d.total / d.page_size)) : 1;
  const t = d?.totals;

  return (
    <Sheet open={!!stage} onOpenChange={(o) => { if (!o) onClose(); }}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 overflow-y-auto sm:w-[720px] sm:max-w-none" data-testid="pipeline-roles-sheet">
        <SheetHeader>
          <SheetTitle>{d?.label ?? 'Requirements at this stage'}</SheetTitle>
          <SheetDescription>
            Each row is one requirement and only its own open positions — an opportunity with requirements at different stages appears
            under each of them.
          </SheetDescription>
        </SheetHeader>
        {t && (
          <p className="mt-3 text-sm" data-testid="pipeline-roles-totals">
            <span className="font-semibold">{plural(t.roles, 'req', 'reqs')} · {plural(t.open_positions, 'open position', 'open positions')}</span>
            <span className="text-muted-foreground"> — the bar you clicked</span>
          </p>
        )}
        {(state.status === 'down' || state.status === 'forbidden') && (
          <p className="mt-4 text-sm text-destructive" data-testid="pipeline-roles-error">Could not load the requirements. Close and try again.</p>
        )}
        {!d && state.status !== 'down' && state.status !== 'forbidden' && <p className="mt-4 text-sm text-muted-foreground">Loading requirements…</p>}
        {d && d.items.length === 0 && <p className="mt-4 text-sm text-muted-foreground">No requirements at this stage.</p>}
        {d && d.items.length > 0 && (
          <div className={cn('mt-3 overflow-x-auto', state.refreshing && 'opacity-60')}>
            <table className="w-full text-sm" data-testid="pipeline-roles-table">
              <thead>
                <tr className="text-left text-xs uppercase text-muted-foreground">
                  <th className="py-1.5 pr-2 font-medium">Requirement</th>
                  <th className="py-1.5 pr-2 font-medium">Opportunity · account</th>
                  <th className="py-1.5 pr-2 font-medium">Owner</th>
                  <th className="py-1.5 pr-2 text-right font-medium">Open positions</th>
                  <th className="py-1.5 pr-2 text-right font-medium">Projected</th>
                  <th className="py-1.5 text-right font-medium">Days in stage</th>
                </tr>
              </thead>
              <tbody>
                {d.items.map((r) => (
                  <tr key={r.role_id} className="border-t border-border/60" data-testid={`pipeline-role-${r.role_id}`}>
                    <td className="py-2 pr-2">
                      <div className="font-medium text-foreground">{r.role_title}</div>
                      <div className="text-xs text-muted-foreground">{r.staffing_type_short} · {r.stage.charAt(0).toUpperCase() + r.stage.slice(1)}</div>
                    </td>
                    <td className="py-2 pr-2">
                      <Link to={`/requirements?requirement_id=${r.requirement_id}`} onClick={onClose}
                        className="font-medium text-primary hover:underline">{r.requirement_title}</Link>
                      <div className="text-xs text-muted-foreground">{[r.short_id, r.account_name].filter(Boolean).join(' · ')}</div>
                    </td>
                    <td className="py-2 pr-2 text-muted-foreground">{r.owner_name ?? '—'}</td>
                    <td className="py-2 pr-2 text-right tabular-nums">
                      {r.open_positions}<span className="text-xs text-muted-foreground"> of {r.total_positions}</span>
                    </td>
                    <td className="py-2 pr-2 text-right tabular-nums">{projectedFor(r)}</td>
                    <td className="py-2 text-right tabular-nums text-muted-foreground">{r.days_in_stage}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="border-t-2 border-border font-semibold" data-testid="pipeline-roles-total-row">
                  <td className="py-2 pr-2" colSpan={3}>Total</td>
                  <td className="py-2 pr-2 text-right tabular-nums">{t?.open_positions}</td>
                  <td className="py-2 pr-2 text-right text-xs font-normal text-muted-foreground" colSpan={2}>
                    {[
                      t?.projected_weekly_gp ? `${fmtMoney(t.projected_weekly_gp)}/wk GP` : null,
                      t?.projected_hiring_fees ? `${fmtMoney(t.projected_hiring_fees)} fees` : null,
                      t?.projected_sow_profit ? `${fmtMoney(t.projected_sow_profit)} SOW` : null,
                    ].filter(Boolean).join(' · ') || '—'}
                  </td>
                </tr>
              </tfoot>
            </table>
            {pages > 1 && (
              <div className="mt-3 flex items-center justify-end gap-2 text-sm" data-testid="pipeline-roles-pager">
                <button type="button" className="rounded border border-border px-2 py-0.5 disabled:opacity-50"
                  disabled={page <= 1 || state.refreshing} onClick={() => setPage((p) => p - 1)}>Previous</button>
                <span className="text-muted-foreground">Page {page} / {pages}</span>
                <button type="button" className="rounded border border-border px-2 py-0.5 disabled:opacity-50"
                  disabled={page >= pages || state.refreshing} onClick={() => setPage((p) => p + 1)}>Next</button>
              </div>
            )}
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
};

export default PipelineRolesSheet;
