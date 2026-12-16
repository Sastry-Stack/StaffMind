/**
 * The companies, or the people, being followed — one table for both, on the
 * shared EntityGrid (server pagination; the routes take no keyword, so the grid
 * shows no search box).
 *
 * "Spent, 30 days" renders only when the server sent it: it sends `spent_30d`
 * to leadership alone, so the column follows the data rather than a role check
 * of its own. "Also competitors" (companies) follows the competitors research
 * names for that company. Unfollow — offered for what is followed on its own or
 * as a competitor; a record's subject is followed because the record exists —
 * goes through the shared ConfirmActionDialog, and the server's reason is shown
 * if it refuses (a followed person can be dropped only by who followed them or
 * a manager).
 */
import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';

import { EntityGrid } from '@/components/enterprise/EntityGrid';
import type { Column } from '@/components/enterprise/DataTable';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { Switch } from '@/components/ui/switch';
import { Research, type FollowedRow } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';

import { AddFollowedRecord } from './AddFollowedRecord';
import { cardActionClass } from './BriefCard';
import { WHERE_LABELS, isRecordKind, money, shortDate } from './format';

export const FOLLOWED_PAGE_SIZE = 20;

type Kind = 'company' | 'person';

const canUnfollow = (row: FollowedRow) =>
  row.in_staffmind === 'followed_only' || row.in_staffmind === 'competitor';

const unfollowMessage = (kind: Kind, name: string) =>
  kind === 'person'
    ? `Everything research found about ${name} is removed with them. What it cost stays in the ledger.`
    : `${name} stops being followed. What was already found about it is kept.`;

export const FollowedTable = ({ kind, reloadKey = 0 }: {
  kind: Kind;
  /** Bump to read the table again (the page does after a new follow). */
  reloadKey?: number;
}) => {
  const [version, setVersion] = useState(0);
  const [showSpend, setShowSpend] = useState(false);
  const [unfollowing, setUnfollowing] = useState<FollowedRow | null>(null);
  const refetch = useCallback(() => setVersion((v) => v + 1), []);

  const fetchPage = useCallback(async ({ page, pageSize }: { page: number; pageSize: number }) => {
    const params = { page, page_size: pageSize };
    const res = kind === 'company' ? await Research.companies(params) : await Research.people(params);
    if (res.rows.some((r) => r.spent_30d !== undefined)) setShowSpend(true);
    return { rows: res.rows, total: res.total };
  }, [kind]);

  const setCompetitors = async (row: FollowedRow, on: boolean) => {
    try {
      await Research.setFollowCompetitors(row.subject_id, on);
      toast.success(on ? `Following ${row.name}'s competitors too.` : `No longer following ${row.name}'s competitors.`);
      refetch();
    } catch (err) {
      toast.error(formatApiError(err));
    }
  };

  const unfollow = async () => {
    if (!unfollowing) return;
    try {
      await Research.unfollow(unfollowing.subject_id);
      toast.success(`No longer following ${unfollowing.name}.`);
      refetch();
    } catch (err) {
      toast.error(formatApiError(err, 'Could not stop following'));
    }
  };

  const noun = kind === 'company' ? 'Company' : 'Person';
  const columns: Column<FollowedRow>[] = [
    {
      key: 'name', header: noun, exportField: 'name',
      cell: (r) => <span className="font-medium text-foreground">{r.name}</span>,
    },
    {
      key: 'in_staffmind', header: 'In our records',
      cell: (r) => (
        <span className="text-sm">
          {WHERE_LABELS[r.in_staffmind] ?? r.in_staffmind}
          {r.in_staffmind === 'followed_only' && r.added_by && (
            <span className="block text-xs text-muted-foreground">
              added by {r.added_by}{r.followed_at ? `, ${shortDate(r.followed_at)}` : ''}
            </span>
          )}
        </span>
      ),
    },
    {
      key: 'followed_through', header: 'Followed through', hideBelow: 'lg',
      cell: (r) => (
        <span className="text-sm text-muted-foreground">
          {r.followed_through.length > 0 ? r.followed_through.join(' · ') : '—'}
        </span>
      ),
    },
    {
      key: 'last_item_at', header: 'Last item',
      cell: (r) => <span className="text-sm">{r.last_item_at ? shortDate(r.last_item_at) : '—'}</span>,
    },
    {
      key: 'new_30d', header: 'New, 30 days', align: 'right',
      cell: (r) => <span className="tabular-nums">{r.new_30d}</span>,
    },
    ...(showSpend ? [{
      key: 'spent_30d', header: 'Spent, 30 days', align: 'right' as const,
      cell: (r: FollowedRow) => (
        <span className="tabular-nums">{r.spent_30d !== undefined ? money(r.spent_30d) : '—'}</span>
      ),
    }] : []),
    ...(kind === 'company' ? [{
      key: 'follow_competitors', header: 'Also competitors',
      cell: (r: FollowedRow) => (r.in_staffmind === 'competitor' ? (
        <span className="text-xs text-muted-foreground">A competitor</span>
      ) : (
        <Switch
          checked={r.follow_competitors === true}
          onCheckedChange={(on) => { void setCompetitors(r, on); }}
          aria-label={`Also follow ${r.name}'s competitors`}
        />
      )),
    }] : []),
    {
      key: 'actions', header: '',
      cell: (r) => (
        <span className="flex flex-wrap justify-end gap-1.5">
          {isRecordKind(r.in_staffmind) && r.record_id && (
            <Link to={`/brief/${r.in_staffmind}/${r.record_id}`} className={cardActionClass}>Brief</Link>
          )}
          {r.in_staffmind === 'followed_only' && (
            <AddFollowedRecord subjectId={r.subject_id} name={r.name} kind={kind} onAdded={refetch} />
          )}
          {canUnfollow(r) && (
            <button type="button" className={cardActionClass} onClick={() => setUnfollowing(r)}>
              Unfollow
            </button>
          )}
        </span>
      ),
    },
  ];

  return (
    <>
      <EntityGrid<FollowedRow>
        queryKey={[kind === 'company' ? 'following-companies' : 'following-people', reloadKey, version]}
        fetchPage={fetchPage}
        columns={columns}
        rowKey={(r) => r.subject_id}
        defaultSort={{ key: 'name', order: 'asc' }}
        pageSize={FOLLOWED_PAGE_SIZE}
        searchable={false}
        countLabel={kind === 'company' ? 'companies' : 'people'}
        emptyTitle={kind === 'company' ? 'No companies followed yet' : 'No people followed yet'}
        emptyMessage="Follow one above, or add an account."
      />
      <ConfirmActionDialog
        open={unfollowing !== null}
        onClose={() => setUnfollowing(null)}
        onConfirm={unfollow}
        title={unfollowing ? `Stop following ${unfollowing.name}?` : 'Stop following?'}
        message={unfollowing ? unfollowMessage(kind, unfollowing.name) : ''}
        confirmLabel="Unfollow"
        tone={kind === 'person' ? 'danger' : 'default'}
      />
    </>
  );
};

export default FollowedTable;
