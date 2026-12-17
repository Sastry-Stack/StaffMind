import { useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Check, ChevronRight, Compass, HelpCircle, MapPin, Route, RotateCcw } from 'lucide-react';

import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem,
  DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '../ui/dropdown-menu';
import { useProductTour } from '../tour/ProductTour';
import { APP_TOUR, FULL_APP_TOUR, seenKey, tourForPath, type Tour } from '../tour/tourSteps';
import { cn } from '@/lib/utils';

function TourMenuRow({
  tour, kind, done, onStart,
}: {
  tour: Tour;
  kind: 'page' | 'app' | 'full';
  done: boolean;
  onStart: () => void;
}) {
  const Icon = kind === 'page' ? MapPin : kind === 'full' ? Route : Compass;
  const crossPage = kind === 'full';
  return (
    <DropdownMenuItem
      onClick={onStart}
      className="flex cursor-pointer items-start gap-2.5 rounded-md px-2 py-2"
    >
      <span
        className={cn(
          'mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md',
          kind === 'page' ? 'bg-primary/10 text-primary'
            : kind === 'full' ? 'bg-warning/10 text-warning'
            : 'bg-info/10 text-info',
        )}
      >
        <Icon className="h-4 w-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span className="truncate text-sm font-medium text-foreground">{tour.label}</span>
          {done && (
            <span
              className="ml-auto inline-flex shrink-0 items-center gap-1 text-xs font-medium text-success"
              title="You have opened this tour before — pick it again to replay"
            >
              <Check className="h-3.5 w-3.5" /> Seen
            </span>
          )}
        </span>
        <span className="mt-0.5 block truncate text-xs text-muted-foreground">
          {tour.steps.length} stop{tour.steps.length === 1 ? '' : 's'}
          {crossPage
            ? ' · visits each destination'
            : tour.steps[0] ? ` · starts at “${tour.steps[0].title}”` : ''}
        </span>
      </span>
      {done ? (
        <RotateCcw className="mt-1.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
      ) : (
        <ChevronRight className="mt-1.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
      )}
    </DropdownMenuItem>
  );
}

export function TourButton() {
  const { start } = useProductTour();
  const location = useLocation();
  const pageTour = tourForPath(location.pathname);
  const [seen, setSeen] = useState<Record<string, boolean>>({});
  const readSeen = () => {
    const ids = [APP_TOUR.id, FULL_APP_TOUR.id, ...(pageTour ? [pageTour.id] : [])];
    const next: Record<string, boolean> = {};
    for (const id of ids) {
      try { next[id] = window.localStorage.getItem(seenKey(id)) === '1'; } catch { next[id] = false; }
    }
    setSeen(next);
  };

  return (
    <DropdownMenu onOpenChange={(o) => { if (o) readSeen(); }}>
      <DropdownMenuTrigger asChild>
        <button
          data-tour="help"
          aria-label="Take a tour"
          title="Guided tour of this page"
          className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-input bg-background px-3 text-sm font-medium text-muted-foreground transition-colors hover:border-primary/30 hover:bg-accent hover:text-foreground"
        >
          <HelpCircle className="h-4 w-4 shrink-0 text-primary" />
          <span className="hidden sm:inline">Take a tour</span>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-[19rem] p-1.5">
        <DropdownMenuLabel className="px-2 pb-1.5 pt-1">
          <span className="block text-sm font-semibold text-foreground">Show me around</span>
          <span className="mt-0.5 block text-xs font-normal text-muted-foreground">
            Short guided walkthroughs. Leave any time — nothing changes.
          </span>
        </DropdownMenuLabel>

        {pageTour ? (
          <TourMenuRow
            tour={pageTour}
            kind="page"
            done={!!seen[pageTour.id]}
            onStart={() => start(pageTour)}
          />
        ) : (
          <p className="mx-1 mb-1 rounded-md border border-dashed border-border bg-muted/30 px-2.5 py-2 text-xs text-muted-foreground">
            <span className="font-medium text-foreground">No tour for this screen yet.</span>{' '}
            The basics tour below covers the navigation and the shared chrome.
          </p>
        )}

        <DropdownMenuSeparator className="my-1" />
        <TourMenuRow
          tour={APP_TOUR}
          kind="app"
          done={!!seen[APP_TOUR.id]}
          onStart={() => start(APP_TOUR)}
        />
        <TourMenuRow
          tour={FULL_APP_TOUR}
          kind="full"
          done={!!seen[FULL_APP_TOUR.id]}
          onStart={() => start(FULL_APP_TOUR)}
        />
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export default TourButton;
