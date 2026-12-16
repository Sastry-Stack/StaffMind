import { useState, type ReactNode } from 'react';
import { Activity as ActivityIcon, type LucideIcon } from 'lucide-react';

import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { RecordChangeList } from '@/components/shared/RecordChangeList';
import { cn } from '@/lib/utils';

/**
 * RecordHistoryCard — the ONE card that carries a record's Activity and its
 * Changes, used by Account, Lead and Opportunity.
 *
 * WHY A CARD AND NOT A SNIPPET PER PAGE. The alternative was adding a `Tabs`
 * strip inside each of the three activity cards, which would triplicate the
 * segment state, the labels, the count convention and the empty copy across
 * three files that already drift. Extracting it means exactly ONE
 * `TabsTrigger` callsite for this capability.
 *
 * WHY `activity` IS A ReactNode. The three surfaces do not share an activity
 * renderer: Account and Lead use `<ActivityTimeline>` (the activities API),
 * while the Opportunity uses `<WorkspaceTimeline>` (a composed backend
 * endpoint, with its own preview/expand behaviour). Hard-coding either would
 * have forced the deal to give up its timeline or the other two to fake one.
 *
 * WHY IT REUSES `ui/tabs`. `TabsList` is already a pill segmented control. The
 * codebase carries three hand-rolled tab patterns (DealDetail's underline
 * strip, Leads' toggle, and a dead `ViewTab` in Contacts); a fourth is not
 * wanted. DealDetail's own underline strip is deliberately left alone — a pill
 * nested inside a page-level underline tab reads as a hierarchy, whereas two
 * underline strips would compete.
 *
 * TWO SEGMENTS, NOT THREE. There is no "All": it would have to merge two
 * independently paginated lists, so past the first page it would either
 * silently cap both or interleave incoherently. If it is ever wanted it belongs
 * behind one endpoint, not a client-side merge.
 */
export const RecordHistoryCard = ({
  entityType,
  entityId,
  title = 'History',
  icon: Icon = ActivityIcon,
  headerActions,
  activity,
  activityLabel = 'Activity History',
  changesRefreshKey,
  anchorId = 'activity-history',
  fill = false,
  className,
}: {
  entityType: 'accounts' | 'leads' | 'opportunities' | 'contacts';
  entityId: string;
  /** Neutral by default ("History"): the card holds BOTH segments, so a title
   *  of "Activity Timeline" above an "Activity History" tab reads as a
   *  duplicate of one half. */
  title?: string;
  icon?: LucideIcon;
  /** "Log Activity" / "View All" — whatever the host page already offered. */
  headerActions?: ReactNode;
  /** The host's own activity renderer. */
  activity: ReactNode;
  activityLabel?: string;
  changesRefreshKey?: number | string;
  /** Kept as a prop because `#activity-history` is a deep-link contract. */
  anchorId?: string;
  /** Stretch to the container (Lead pairs this card with Documents). */
  fill?: boolean;
  className?: string;
}) => {
  const [tab, setTab] = useState<'activity' | 'changes'>('activity');
  // Lazy: the Changes query must not fire until someone asks for it, so opening
  // a record costs no extra request.
  const [changesOpened, setChangesOpened] = useState(false);

  return (
    <div
      id={anchorId}
      className={cn(
        'scroll-mt-4 rounded-xl border border-border bg-card p-4 shadow-card',
        // A FIXED height in `fill` mode, not h-full (2026-08-26). h-full only
        // fills whatever the grid row already is, and with `items-stretch` the
        // row is sized by its TALLEST child — so the history card grew without
        // limit as records accumulated and dragged the Documents card down with
        // it. Pinning the height makes the list scroll INSIDE the card, which is
        // the point of a history panel: the record count must not change the
        // page layout. A caller can still override via className (tailwind-merge
        // keeps the last height class).
        fill && 'flex h-[28rem] min-h-0 flex-col',
        className,
      )}
    >
      <div className="mb-2 flex shrink-0 items-center justify-between gap-2">
        <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          <Icon className="h-3 w-3 text-primary" />
          {title}
        </p>
        {headerActions}
      </div>

      <Tabs
        value={tab}
        onValueChange={(v) => {
          const next = v as 'activity' | 'changes';
          setTab(next);
          if (next === 'changes') setChangesOpened(true);
        }}
        className={cn(fill && 'flex min-h-0 flex-1 flex-col')}
      >
        {/* `self-start` matters only in `fill` mode: there the Tabs root is a
            flex COLUMN, so an un-pinned TabsList stretches edge-to-edge and its
            internal centring pushes the two triggers to the middle of the card.
            That is why the Lead's strip looked centred while the Opportunity's
            and Account's (block layout, natural width) sat left. Pinning it
            makes all three identical. */}
        <TabsList className="mb-2 shrink-0 self-start">
          <TabsTrigger value="activity" data-testid="tab-record-activity">
            {activityLabel}
          </TabsTrigger>
          {/* Never disabled at zero — a grey tab cannot explain itself, so let
              the click land on the empty state (project rule). */}
          <TabsTrigger value="changes" data-testid="tab-record-changes">
            Audit History
          </TabsTrigger>
        </TabsList>

        <TabsContent
          value="activity"
          className={cn('mt-0', fill && 'min-h-0 flex-1 data-[state=active]:flex data-[state=active]:flex-col')}
        >
          {activity}
        </TabsContent>

        <TabsContent
          value="changes"
          className={cn('mt-0', fill && 'min-h-0 flex-1 data-[state=active]:flex data-[state=active]:flex-col')}
        >
          {changesOpened ? (
            <RecordChangeList
              entityType={entityType}
              entityId={entityId}
              refreshKey={changesRefreshKey}
              fill={fill}
            />
          ) : null}
        </TabsContent>
      </Tabs>
    </div>
  );
};

export default RecordHistoryCard;
