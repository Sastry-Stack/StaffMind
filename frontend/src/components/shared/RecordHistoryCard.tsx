import { useState, type ReactNode } from 'react';
import { Activity as ActivityIcon, type LucideIcon } from 'lucide-react';

import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { RecordChangeList } from '@/components/shared/RecordChangeList';
import { cn } from '@/lib/utils';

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
  title?: string;
  icon?: LucideIcon;
  headerActions?: ReactNode;
  activity: ReactNode;
  activityLabel?: string;
  changesRefreshKey?: number | string;
  anchorId?: string;
  fill?: boolean;
  className?: string;
}) => {
  const [tab, setTab] = useState<'activity' | 'changes'>('activity');
  const [changesOpened, setChangesOpened] = useState(false);

  return (
    <div
      id={anchorId}
      className={cn(
        'scroll-mt-4 rounded-xl border border-border bg-card p-4 shadow-card',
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
        <TabsList className="mb-2 shrink-0 self-start">
          <TabsTrigger value="activity" data-testid="tab-record-activity">
            {activityLabel}
          </TabsTrigger>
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
