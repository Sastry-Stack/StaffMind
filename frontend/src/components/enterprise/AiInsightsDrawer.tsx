import { useState, useImperativeHandle, forwardRef, type ReactNode } from 'react';
import { Sparkles } from 'lucide-react';

import { Button } from '@/components/ui/button';
import {
  Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription,
} from '@/components/ui/sheet';

/**
 * AiInsightsDrawer — the standard "AI layer" pattern.
 *
 * The page leads with the real data (KPIs, tables, records); the AI narrative
 * (executive briefings, recommendations, coach reasoning) lives one click away
 * in a right-side slide-over — the same shape as Salesforce Einstein / MS
 * Copilot / Notion AI. Keeps the data above the fold instead of burying it
 * under a wall of AI prose, while the AI is always one tap away.
 *
 * Self-contained: renders its own trigger button + Sheet. Pass the AI panel(s)
 * as children; they mount only when the drawer opens (lazy — the AI fetch does
 * not run on page load).
 *
 * `hideTrigger` + the forwarded `open()` handle let a host page use its own
 * element (e.g. a preview card) as the trigger instead of the built-in
 * button — same drawer/lazy-mount contract, a different door into it.
 */
export type AiInsightsDrawerHandle = { open: () => void };

export const AiInsightsDrawer = forwardRef<AiInsightsDrawerHandle, {
  title?: string;
  triggerLabel?: string;
  description?: string;
  hideTrigger?: boolean;
  children: ReactNode;
}>(({
  title = 'AI briefing',
  triggerLabel = 'AI briefing',
  description,
  hideTrigger = false,
  children,
}, ref) => {
  const [open, setOpen] = useState(false);
  useImperativeHandle(ref, () => ({ open: () => setOpen(true) }), []);
  return (
    <>
      {!hideTrigger && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => setOpen(true)}
          className="border-primary/30 text-primary hover:bg-primary/5"
        >
          <Sparkles className="mr-1.5 h-4 w-4" /> {triggerLabel}
        </Button>
      )}
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent className="flex w-full flex-col gap-0 overflow-y-auto sm:max-w-3xl lg:max-w-4xl">
          <SheetHeader className="space-y-1">
            <SheetTitle className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" /> {title}
            </SheetTitle>
            {description && <SheetDescription>{description}</SheetDescription>}
          </SheetHeader>
          {/* Lazy: children (and their data fetches) mount only while open. */}
          <div className="mt-4">{open && children}</div>
        </SheetContent>
      </Sheet>
    </>
  );
});
AiInsightsDrawer.displayName = 'AiInsightsDrawer';

export default AiInsightsDrawer;
