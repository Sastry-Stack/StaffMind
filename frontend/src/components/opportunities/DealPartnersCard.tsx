import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { motion } from 'framer-motion';
import { Users, Plus, X, Loader2, Cpu, Layers } from 'lucide-react';
import { Opportunities as OpportunitiesApi, type RemoteRecord } from '@/lib/api/endpoints';

/**
 * DealPartnersCard — Slice F.
 *
 * Lists the OpportunityPartner rows attached to a deal and lets the
 * user add/remove. Two partner types backed by the PartnerType enum:
 *
 *   solution    — implementation / delivery partners
 *   technology  — software / platform partners
 *
 * Add is an inline form (name + type select) that POSTs to
 * /opportunities/:id/partners. Remove DELETEs by partner_id. Both
 * paths are optimistic with rollback on failure.
 */

type PartnerType = 'solution' | 'technology';

type Partner = {
  id: string;
  partner_name: string;
  partner_type: PartnerType;
};

const toPartner = (r: RemoteRecord): Partner => ({
  id: String(r.id ?? ''),
  partner_name: String(r.partner_name ?? '—'),
  partner_type: (r.partner_type === 'technology' ? 'technology' : 'solution'),
});

type Props = {
  opportunityId: string;
};

export const DealPartnersCard = ({ opportunityId }: Props) => {
  const [partners, setPartners] = useState<Partner[]>([]);
  const [loading, setLoading] = useState(true);
  const [showAdd, setShowAdd] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const guard = useFieldGuard<'partnerName'>();
  const [draftName, setDraftName] = useState('');
  const [draftType, setDraftType] = useState<PartnerType>('solution');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const rows = await OpportunitiesApi.listPartners(opportunityId);
      setPartners((rows ?? []).map(toPartner));
    } catch {
      /* non-fatal: partners list is optional; the empty state covers a failed load */
    } finally {
      setLoading(false);
    }
  }, [opportunityId]);

  useEffect(() => {
    load();
  }, [load]);

  const handleAdd = async () => {
    const name = draftName.trim();
    if (name.length < 2) {
      guard.block('partnerName', 'Partner name needs at least 2 characters.');
      return;
    }
    guard.clear();
    setAdding(true);
    try {
      // The POST returns the full enriched OpportunityResponse, so we
      // re-fetch the partner list afterwards rather than parse the
      // response payload. One extra round-trip but keeps types simple.
      await OpportunitiesApi.addPartner(opportunityId, {
        partner_name: name,
        partner_type: draftType,
      });
      await load();
      toast.success(`${name} attached as ${draftType} partner`);
      setShowAdd(false);
      setDraftName('');
      setDraftType('solution');
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to add partner')
        : 'Failed to add partner';
      toast.error(msg);
    } finally {
      setAdding(false);
    }
  };

  const handleRemove = async (id: string, name: string) => {
    setBusyId(id);
    const prev = partners;
    setPartners((p) => p.filter((x) => x.id !== id));
    try {
      await OpportunitiesApi.removePartner(opportunityId, id);
      toast.success(`${name} removed`);
    } catch (err) {
      setPartners(prev);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to remove partner')
        : 'Failed to remove partner';
      toast.error(msg);
    } finally {
      setBusyId(null);
    }
  };

  const TypeIcon = ({ type }: { type: PartnerType }) =>
    type === 'technology' ? <Cpu className="h-3 w-3" /> : <Layers className="h-3 w-3" />;

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.1 }}
      className="rounded-xl border border-border bg-card p-5 shadow-card"
    >
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Users className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold">Deal Partners</h3>
          {partners.length > 0 && (
            <span className="rounded-full bg-primary/10 px-1.5 text-xs font-semibold text-primary tabular-nums">
              {partners.length}
            </span>
          )}
        </div>
        {!showAdd && (
          <button
            onClick={() => setShowAdd(true)}
            className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-1 text-xs font-medium hover:bg-accent"
          >
            <Plus className="h-3 w-3" /> Add
          </button>
        )}
      </div>

      {loading ? (
        <div className="py-4 text-center text-xs text-muted-foreground">Loading…</div>
      ) : partners.length === 0 && !showAdd ? (
        <div className="rounded-lg border border-dashed border-border bg-muted/20 p-3 text-center">
          <p className="text-xs text-muted-foreground">
            No partners attached. Add a solution or technology partner if this deal involves one.
          </p>
        </div>
      ) : (
        <div className="space-y-2">
          {partners.map((p) => (
            <div
              key={p.id}
              className="group flex items-center justify-between gap-2 rounded-lg border border-border bg-muted/20 px-2.5 py-2 transition-colors hover:border-primary/30"
            >
              <div className="flex min-w-0 items-center gap-2">
                <div className={`flex h-6 w-6 items-center justify-center rounded ${
                  p.partner_type === 'technology' ? 'bg-info/15 text-info' : 'bg-success/15 text-success'
                }`}>
                  <TypeIcon type={p.partner_type} />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-xs font-medium">{p.partner_name}</p>
                  <p className="text-xs text-muted-foreground capitalize">{p.partner_type} partner</p>
                </div>
              </div>
              <button
                onClick={() => handleRemove(p.id, p.partner_name)}
                disabled={busyId === p.id}
                className="shrink-0 rounded p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-destructive/10 hover:text-destructive group-hover:opacity-100 disabled:opacity-50"
                title="Remove partner"
              >
                {busyId === p.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <X className="h-3 w-3" />}
              </button>
            </div>
          ))}
        </div>
      )}

      {showAdd && (
        <div className="mt-3 rounded-lg border border-primary/20 bg-card dark:bg-primary/5 p-2.5 space-y-2">
          <input
            type="text"
            value={draftName}
            onChange={(e) => setDraftName(e.target.value)}
            placeholder="Partner name (e.g. Microsoft)"
            {...guard.mark('partnerName')}
            className={cn('w-full rounded-md border border-input bg-background px-2 py-1.5 text-xs outline-none focus:ring-2 focus:ring-primary/20',
                          guard.bad('partnerName'))}
            autoFocus
          />
          <FieldError guard={guard} field="partnerName" />
          <select
            value={draftType}
            onChange={(e) => setDraftType(e.target.value as PartnerType)}
            className="w-full rounded-md border border-input bg-background px-2 py-1.5 text-xs outline-none focus:ring-2 focus:ring-primary/20"
          >
            <option value="solution">Solution partner</option>
            <option value="technology">Technology partner</option>
          </select>
          <div className="flex items-center gap-2">
            <button
              onClick={handleAdd}
              disabled={adding || draftName.trim().length < 2}
              className="flex-1 rounded-md bg-primary px-2 py-1 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            >
              {adding ? <Loader2 className="mx-auto h-3 w-3 animate-spin" /> : 'Add partner'}
            </button>
            <button
              onClick={() => { setShowAdd(false); setDraftName(''); setDraftType('solution'); }}
              className="rounded-md border border-border bg-card px-2 py-1 text-xs font-medium hover:bg-accent"
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </motion.div>
  );
};

export default DealPartnersCard;
