import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Calendar, Check, Loader2 } from 'lucide-react';
import {
  Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle,
} from '@/components/ui/sheet';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { Calendar as CalendarPicker } from '@/components/ui/calendar';
import { RegionPicker, ContactPicker, ServiceOfferingPicker, UserPicker } from '@/components/pickers';
import { isManagerPlus, OPPORTUNITY_OWNER_ROLES } from '@/lib/roles';
import { formatApiError } from '@/lib/api/formatError';
import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import { RegionQuickCreateModal } from '@/components/shared/RegionQuickCreateModal';
import { OfferingQuickCreateModal } from '@/components/shared/OfferingQuickCreateModal';
import { useAuth } from '@/contexts/AuthContext';
import { canAddCatalogEntry, canAddRegion } from '@/lib/roles';
import { Opportunities as OpportunitiesApi } from '@/lib/api/endpoints';
import { isStageRegression, toOpportunity } from '@/lib/api/adapters';
import { PromptDialog } from '@/components/ui/PromptDialog';
import { formatDate } from '@/lib/format';
import type { Opportunity } from '@/lib/types';

const OPEN_STAGES: { value: Opportunity['stage']; label: string }[] = [
  { value: 'qualifying', label: 'Qualifying' },
  { value: 'developing', label: 'Developing' },
  { value: 'proposing', label: 'Proposing' },
  { value: 'closing', label: 'Closing' },
];

const CURRENCIES = ['USD', 'EUR', 'GBP', 'JPY', 'AUD', 'CAD', 'CHF', 'INR'];

const ENGAGEMENT_TYPE_OPTIONS: { value: string; label: string }[] = [
  { value: 't_and_m', label: 'Time & materials' },
  { value: 'fixed_bid', label: 'Fixed bid' },
  { value: 'managed_services', label: 'Managed services' },
  { value: 'mixed', label: 'Mixed' },
];

type Draft = {
  name: string;
  value: string;
  currency: string;
  probability: string;
  stage: Opportunity['stage'];
  expectedClose: string;
  regionId: string;
  primaryContactId: string;
  serviceOfferingId: string;
  engagementType: string;
  notes: string;
  hasPromise: boolean;
  ownerUserId: string;
};

const draftFrom = (opp: Opportunity): Draft => ({
  name: opp.name ?? '',
  value: String(opp.value ?? ''),
  currency: opp.currency,
  probability: String(opp.probability ?? 0),
  stage: opp.stage,
  expectedClose: opp.expectedClose ?? '',
  regionId: opp.regionId ?? '',
  primaryContactId: opp.primaryContactId ?? '',
  serviceOfferingId: opp.serviceOfferingId ?? '',
  engagementType: '',
  notes: opp.notes ?? '',
  hasPromise: opp.hasPromise ?? false,
  ownerUserId: opp.ownerUserId ?? '',
});

export const EditDealDrawer = ({
  open,
  opportunity,
  onClose,
  onSaved,
}: {
  open: boolean;
  opportunity: Opportunity | null;
  onClose: () => void;
  onSaved: (updated: Opportunity) => void;
}) => {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [regressionAsk, setRegressionAsk] = useState(false);
  const [showNewContact, setShowNewContact] = useState(false);
  const [contactReloadKey, setContactReloadKey] = useState(0);
  const { user } = useAuth();
  const isAdmin = user?.role === 'org_admin' || user?.role === 'super_admin';
  const isClosedDeal = opportunity?.stage === 'closed_won' || opportunity?.stage === 'closed_lost';
  const canReassign = isManagerPlus(user?.role) && !isClosedDeal;
  const qc = useQueryClient();
  const [showNewRegion, setShowNewRegion] = useState(false);
  const [showNewOffering, setShowNewOffering] = useState(false);
  const [regionReloadKey, setRegionReloadKey] = useState(0);
  const [offeringReloadKey, setOfferingReloadKey] = useState(0);

  useEffect(() => {
    if (open && opportunity) setDraft(draftFrom(opportunity));
    if (!open) setDraft(null);
  }, [open, opportunity]);

  const [savedEngagement, setSavedEngagement] = useState('');
  useEffect(() => {
    setSavedEngagement('');
    if (!open || !opportunity) return;
    let cancelled = false;
    OpportunitiesApi.get(opportunity.id)
      .then((raw) => {
        if (cancelled) return;
        const et = (raw as Record<string, unknown>).engagement_type;
        const current = typeof et === 'string' ? et : '';
        setSavedEngagement(current);
        setDraft((d) => (d && d.engagementType === '' ? { ...d, engagementType: current } : d));
      })
      .catch(() => { });
    return () => { cancelled = true; };
  }, [open, opportunity]);

  const set = <K extends keyof Draft>(k: K, v: Draft[K]) =>
    setDraft((d) => (d ? { ...d, [k]: v } : d));

  const handleSave = async (regressionReason?: string) => {
    if (!opportunity || !draft) return;
    if (draft.name.trim().length < 3) {
      toast.error('A deal needs a name of at least 3 characters.');
      return;
    }
    setSaving(true);
    try {
      const detailsBody: Record<string, unknown> = {};
      const newName = draft.name.trim();
      if (newName && newName !== opportunity.name) detailsBody.name = newName;
      const newTcv = draft.value === '' ? null : Number(draft.value);
      if (newTcv !== opportunity.value) detailsBody.tcv_amount = newTcv;
      if (draft.currency !== opportunity.currency) detailsBody.tcv_currency = draft.currency;
      const newClose = draft.expectedClose || null;
      if (newClose !== (opportunity.expectedClose || null)) detailsBody.expected_close_date = newClose;
      const newNotes = draft.notes.trim() === '' ? null : draft.notes;
      if (newNotes !== (opportunity.notes || null)) detailsBody.notes = newNotes;
      if (draft.regionId && draft.regionId !== (opportunity.regionId ?? '')) {
        detailsBody.region_id = draft.regionId;
      }
      if (draft.primaryContactId !== (opportunity.primaryContactId ?? '')) {
        detailsBody.primary_contact_id = draft.primaryContactId || null;
      }
      if (draft.serviceOfferingId && draft.serviceOfferingId !== (opportunity.serviceOfferingId ?? '')) {
        detailsBody.service_offering_id = draft.serviceOfferingId;
      }
      if (draft.engagementType !== savedEngagement) {
        detailsBody.engagement_type = draft.engagementType || null;
      }

      const stageChanged = draft.stage !== opportunity.stage;
      const probChanged = Number(draft.probability) !== opportunity.probability;

      let latest: Opportunity | null = null;
      if (Object.keys(detailsBody).length > 0) {
        const saved = await OpportunitiesApi.updateDetails(opportunity.id, detailsBody);
        latest = toOpportunity(saved as Record<string, unknown>);
      }
      if (stageChanged) {
        const saved = await OpportunitiesApi.changeStage(
          opportunity.id, draft.stage, regressionReason,
        );
        latest = toOpportunity(saved as Record<string, unknown>);
      }
      if (draft.hasPromise !== (opportunity.hasPromise ?? false)) {
        const saved = await OpportunitiesApi.promise(opportunity.id, {
          has_promise: draft.hasPromise,
        });
        latest = toOpportunity(saved as Record<string, unknown>);
      }
      if (probChanged) {
        const saved = await OpportunitiesApi.changeProbability(opportunity.id, Number(draft.probability));
        latest = toOpportunity(saved as Record<string, unknown>);
      }
      const ownerChanged = canReassign
        && !!draft.ownerUserId
        && draft.ownerUserId !== (opportunity.ownerUserId ?? '');
      if (ownerChanged) {
        try {
          const saved = await OpportunitiesApi.reassign(opportunity.id, {
            new_owner_user_id: draft.ownerUserId,
          });
          latest = toOpportunity(saved as Record<string, unknown>);
        } catch (err) {
          if (latest) onSaved(latest);
          toast.error(formatApiError(err, 'Owner not changed'), {
            description: latest ? 'Your other changes were saved.' : undefined,
          });
          setSaving(false);
          return;
        }
      }
      if (latest) {
        onSaved(latest);
        qc.invalidateQueries({ queryKey: ['reports'] });
        toast.success('Deal updated');
      } else {
        toast.success('No changes to save');
      }
      onClose();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to save changes')
        : 'Failed to save changes';
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Sheet open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 overflow-y-auto sm:w-[640px] sm:max-w-none lg:w-1/2">
        <SheetHeader>
          <SheetTitle>Edit deal details</SheetTitle>
          <SheetDescription>{opportunity?.name}</SheetDescription>
        </SheetHeader>

        {draft && (
          <div className="flex-1 space-y-4 py-4">
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">
                Deal name
              </label>
              <input
                value={draft.name}
                onChange={(e) => set('name', e.target.value)}
                placeholder="Deal name"
                aria-label="Deal name"
                data-testid="input-deal-name"
                className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Deal Value (TCV)</label>
                <div className="flex items-center gap-1.5">
                  <input
                    type="number"
                    min="0"
                    step="1000"
                    value={draft.value}
                    onChange={(e) => set('value', e.target.value)}
                    className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
                  />
                  <select
                    value={draft.currency}
                    onChange={(e) => set('currency', e.target.value)}
                    className="h-9 rounded-md border border-input bg-background px-1 text-xs outline-none"
                  >
                    {CURRENCIES.map((c) => <option key={c}>{c}</option>)}
                  </select>
                </div>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Probability (%)</label>
                <input
                  type="number"
                  min="0"
                  max="100"
                  value={draft.probability}
                  onChange={(e) => set('probability', e.target.value)}
                  className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Stage</label>
              <select
                value={draft.stage}
                onChange={(e) => set('stage', e.target.value as Opportunity['stage'])}
                className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
              >
                {OPEN_STAGES.map((s) => (
                  <option key={s.value} value={s.value}>{s.label}</option>
                ))}
              </select>
              <p className="mt-1 text-xs text-muted-foreground">
                Stage moves are validated by the server-side stage machine.
                Closing the deal happens via Mark Won / Mark Lost, not here.
              </p>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Expected Close</label>
              <Popover>
                <PopoverTrigger asChild>
                  <button
                    type="button"
                    className="inline-flex h-9 w-full items-center justify-between gap-1.5 rounded-md border border-input bg-background px-2 text-sm hover:bg-accent"
                  >
                    <span className={draft.expectedClose ? 'text-foreground' : 'text-muted-foreground'}>
                      {draft.expectedClose ? formatDate(draft.expectedClose) : 'Pick a date'}
                    </span>
                    <Calendar className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  </button>
                </PopoverTrigger>
                <PopoverContent align="start" className="w-auto p-0">
                  <CalendarPicker
                    mode="single"
                    selected={draft.expectedClose ? new Date(draft.expectedClose) : undefined}
                    onSelect={(d) => {
                      if (!d) { set('expectedClose', ''); return; }
                      const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
                      set('expectedClose', iso);
                    }}
                    initialFocus
                  />
                  {draft.expectedClose && (
                    <div className="border-t border-border p-2">
                      <button
                        type="button"
                        onClick={() => set('expectedClose', '')}
                        className="w-full rounded-md px-2 py-1.5 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
                      >
                        Clear date
                      </button>
                    </div>
                  )}
                </PopoverContent>
              </Popover>
              {!draft.expectedClose && (
                <p className="mt-1 text-xs text-warning">
                  Without an expected close date this deal is excluded from the
                  forecast. Set a date to have it counted.
                </p>
              )}
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Region</label>
              <RegionPicker
                value={draft.regionId}
                reloadKey={regionReloadKey}
                onChange={(id) => set('regionId', id)}
                onAddNew={canAddRegion(user?.role) ? () => setShowNewRegion(true) : undefined}
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Service Line</label>
              <ServiceOfferingPicker
                value={draft.serviceOfferingId}
                reloadKey={offeringReloadKey}
                onChange={(id) => set('serviceOfferingId', id)}
                onAddNew={canAddCatalogEntry(user?.role) ? () => setShowNewOffering(true) : undefined}
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Engagement Type</label>
              <select
                value={draft.engagementType}
                onChange={(e) => set('engagementType', e.target.value)}
                className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
              >
                <option value="">Not set</option>
                {ENGAGEMENT_TYPE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Owner</label>
              {canReassign ? (
                <>
                  <UserPicker
                    roles={OPPORTUNITY_OWNER_ROLES}
                    value={draft.ownerUserId}
                    onChange={(id) => set('ownerUserId', id)}
                    clearable={false}
                    testid="picker-deal-owner"
                  />
                  {draft.ownerUserId !== (opportunity?.ownerUserId ?? '') && (
                    <p className="mt-1 text-xs text-primary">
                      Ownership changes when you save. It is recorded in the deal&rsquo;s history.
                    </p>
                  )}
                </>
              ) : (
                <>
                  <p className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-sm">
                    {opportunity?.owner ?? '—'}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {isClosedDeal
                      ? 'A closed deal keeps its owner — the result is already credited to them.'
                      : 'Only a sales manager or admin can reassign a deal.'}
                  </p>
                </>
              )}
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Primary Contact</label>
              <ContactPicker
                accountId={opportunity?.accountId ?? null}
                value={draft.primaryContactId}
                reloadKey={contactReloadKey}
                onChange={(id) => set('primaryContactId', id)}
                onAddNew={opportunity?.accountId ? () => setShowNewContact(true) : undefined}
              />
            </div>

            <div>
              <label className="mb-2 flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>Promise (commit to forecast)</span>
                <input
                  type="checkbox"
                  checked={draft.hasPromise}
                  onChange={(e) => set('hasPromise', e.target.checked)}
                  className="h-4 w-4 accent-primary"
                  aria-label="Promise — commit this deal to the forecast"
                />
              </label>
              <p className="mb-3 text-xs text-muted-foreground/80">
                Promised open deals are the ones counted in the weighted
                pipeline. Un-promised deals stay visible but out of the
                forecast.
              </p>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Notes</label>
              <textarea
                rows={4}
                value={draft.notes}
                onChange={(e) => set('notes', e.target.value)}
                placeholder="Free-form notes — competitive intel, customer constraints, internal context…"
                className="w-full resize-none rounded-md border border-input bg-background p-2 text-sm outline-none focus:ring-2 focus:ring-ring"
              />
            </div>
          </div>
        )}

        <SheetFooter className="gap-2 border-t border-border pt-4">
          <button
            onClick={onClose}
            disabled={saving}
            className="rounded-lg border border-border px-4 py-2 text-sm font-medium transition-colors hover:bg-accent disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            onClick={() => {
              if (draft && opportunity && draft.stage !== opportunity.stage
                  && isStageRegression(opportunity.stage, draft.stage)) {
                setRegressionAsk(true);
                return;
              }
              void handleSave();
            }}
            disabled={saving || !draft}
            data-testid="save-deal-edit"
            className="inline-flex items-center justify-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50"
          >
            {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
            Save changes
          </button>
        </SheetFooter>
      </SheetContent>
          <PromptDialog
        open={regressionAsk}
        title="Moving the deal backward"
        message="Backward stage moves are recorded with a reason (deal governance)."
        label="Why is this deal moving back?"
        required
        confirmLabel="Move stage"
        onConfirm={(reason) => { setRegressionAsk(false); void handleSave(reason); }}
        onClose={() => setRegressionAsk(false)}
      />
      <ContactQuickCreateModal
        open={showNewContact}
        accountId={opportunity?.accountId ?? ''}
        onClose={() => setShowNewContact(false)}
        onCreated={(c) => { setContactReloadKey((k) => k + 1); set('primaryContactId', c.id); }}
      />
      <RegionQuickCreateModal
        open={showNewRegion}
        onClose={() => setShowNewRegion(false)}
        onCreated={(r) => { setRegionReloadKey((k) => k + 1); set('regionId', r.id); }}
      />
      <OfferingQuickCreateModal
        open={showNewOffering}
        onClose={() => setShowNewOffering(false)}
        onCreated={(o) => { setOfferingReloadKey((k) => k + 1); set('serviceOfferingId', o.id); }}
      />
    </Sheet>
  );
};
