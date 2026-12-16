/**
 * Competitors: each with what it is, the page that named it and its latest
 * news; how the list was made; and Edit the list (a shadcn Dialog). What the
 * person leaves in the dialog IS the list — research then follows it.
 */
import { useState } from 'react';
import { toast } from 'sonner';

import { Research, type BriefCompetitor, type BriefKind, type BriefOut } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { Button } from '@/components/ui/button';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';

import { BriefCard, cardActionClass } from './BriefCard';
import { shortDate } from './format';
import { SourceLink } from './SourceLink';

const Competitor = ({ c }: { c: BriefCompetitor }) => (
  <li className="flex flex-col gap-1 py-3 first:pt-0 last:pb-0">
    <span className="text-sm font-medium text-foreground">{c.name}</span>
    {c.snapshot && <span className="text-sm text-muted-foreground">{c.snapshot}</span>}
    {c.source && <SourceLink source={c.source} />}
    {c.latest.length > 0 && (
      <ul className="mt-1 flex flex-col gap-1.5 border-l border-border pl-3">
        {c.latest.map((i) => (
          <li key={i.id} className="grid grid-cols-[4.5rem_1fr] gap-x-2">
            <span className="text-xs text-muted-foreground">{shortDate(i.source.published_at ?? i.found_at)}</span>
            <div className="min-w-0">
              <span className="block text-sm text-foreground">{i.headline}</span>
              <SourceLink source={i.source} />
            </div>
          </li>
        ))}
      </ul>
    )}
  </li>
);

export const CompetitorsCard = ({ kind, recordId, companyName, competitors, onChanged }: {
  kind: BriefKind;
  recordId: string;
  companyName: string;
  competitors: BriefOut['competitors'];
  /** The list was saved; reload the brief. */
  onChanged: () => void;
}) => {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [saving, setSaving] = useState(false);
  const n = competitors.items.length;

  const openEditor = () => {
    setText(competitors.items.map((c) => c.name).join('\n'));
    setOpen(true);
  };

  const save = async () => {
    const names = text.split('\n').map((s) => s.trim()).filter(Boolean);
    setSaving(true);
    try {
      await Research.setCompetitors(kind, recordId, { names });
      toast.success('Competitor list saved');
      setOpen(false);
      onChanged();
    } catch (err) {
      toast.error(formatApiError(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <BriefCard
      title="Competitors"
      meta={`${n} found for ${companyName}, with their latest news`}
      action={competitors.editable
        ? <button type="button" onClick={openEditor} className={cardActionClass}>Edit the list</button>
        : undefined}
    >
      {n === 0 ? (
        <p className="text-sm text-muted-foreground">No competitors on the list yet.</p>
      ) : (
        <ul className="flex flex-col divide-y divide-border">
          {competitors.items.map((c) => <Competitor key={c.subject_id} c={c} />)}
        </ul>
      )}

      <Dialog open={open} onOpenChange={(v) => { if (!saving) setOpen(v); }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Edit the competitor list</DialogTitle>
            <DialogDescription>
              {`The companies you leave here are ${companyName}'s competitors; research then follows your list.`}
            </DialogDescription>
          </DialogHeader>
          <label htmlFor="brief-competitors" className="text-xs font-medium text-muted-foreground">One company per line</label>
          <Textarea id="brief-competitors" rows={8} value={text} onChange={(e) => setText(e.target.value)} />
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)} disabled={saving}>Cancel</Button>
            <Button onClick={save} disabled={saving}>Save the list</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </BriefCard>
  );
};

export default CompetitorsCard;
