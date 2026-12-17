import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { motion, AnimatePresence } from 'framer-motion';
import { toast } from 'sonner';
import {
  ArrowLeft, ArrowRight, Sparkles, Check, CheckCircle2, Briefcase, DollarSign,
  Calendar as CalendarIcon,
  Building2, MapPin, Tag, Percent, Loader2, User as UserIcon,
} from 'lucide-react';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { AccountPicker, ContactPicker, RegionPicker, ServiceOfferingPicker } from '@/components/pickers';
import { AccountQuickCreateModal } from '@/components/shared/AccountQuickCreateModal';
import { RegionQuickCreateModal } from '@/components/shared/RegionQuickCreateModal';
import { OfferingQuickCreateModal } from '@/components/shared/OfferingQuickCreateModal';
import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import { formatCurrency, formatDate, type Currency } from '@/lib/format';
import { CURRENCY_OPTIONS, formatCurrencyOption } from '@/lib/currencies';
import {
  Opportunities as OpportunitiesApi,
  Regions as RegionsApi,
} from '@/lib/api/endpoints';
import { toOpportunity } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { DateField } from '@/components/shared/DateField';
import { cn } from '@/lib/utils';
import { useAuth } from '@/contexts/AuthContext';
import { canAddCatalogEntry, canAddRegion } from '@/lib/roles';
import type { Opportunity } from '@/lib/types';


type Stage = 'qualifying' | 'developing' | 'proposing' | 'closing';

const DEFAULT_PROBABILITY: Record<Stage, number> = {
  qualifying: 20,
  developing: 40,
  proposing: 70,
  closing: 90,
};

const STAGE_LABELS: Record<Stage, string> = {
  qualifying: 'Qualifying',
  developing: 'Developing',
  proposing: 'Proposing',
  closing: 'Closing',
};

const ENGAGEMENT_TYPE_OPTIONS: { value: string; label: string }[] = [
  { value: 't_and_m', label: 'Time & materials' },
  { value: 'fixed_bid', label: 'Fixed bid' },
  { value: 'managed_services', label: 'Managed services' },
  { value: 'mixed', label: 'Mixed' },
];

type WizardState = {
  name: string;
  accountId: string;
  primaryContactId: string;
  serviceOfferingId: string;
  regionId: string;
  value: string;
  currency: string;
  engagementType: string;
  stage: Stage;
  probability: string;
  expectedClose: string;
};

const INITIAL: WizardState = {
  name: '',
  accountId: '',
  primaryContactId: '',
  serviceOfferingId: '',
  regionId: '',
  value: '',
  currency: 'USD',
  engagementType: '',
  stage: 'qualifying',
  probability: '20',
  expectedClose: '',
};

type GuardField =
  | 'name' | 'accountId' | 'serviceOfferingId' | 'regionId' | 'value' | 'expectedClose';

type Props = {
  open: boolean;
  onClose: () => void;
  onCreated: (opp: Opportunity) => void;
};

export const OpportunityCreateWizard = ({ open, onClose, onCreated }: Props) => {
  const { user } = useAuth();
  const isAdmin = user?.role === 'org_admin' || user?.role === 'super_admin';

  const qc = useQueryClient();

  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [state, setState] = useState<WizardState>(INITIAL);
  const [submitting, setSubmitting] = useState(false);

  const [showNewAccountModal, setShowNewAccountModal] = useState(false);
  const [accountPickerReloadKey, setAccountPickerReloadKey] = useState(0);

  const [showNewRegionModal, setShowNewRegionModal] = useState(false);
  const guard = useFieldGuard<GuardField>();
  const [regionPickerReloadKey, setRegionPickerReloadKey] = useState(0);

  const [showNewOfferingModal, setShowNewOfferingModal] = useState(false);
  const [offeringPickerReloadKey, setOfferingPickerReloadKey] = useState(0);

  const [showNewContactModal, setShowNewContactModal] = useState(false);
  const [contactPickerReloadKey, setContactPickerReloadKey] = useState(0);

  useEffect(() => {
    if (open) {
      setStep(1);
      setState(INITIAL);
      setSubmitting(false);
      setShowNewAccountModal(false);
      setShowNewRegionModal(false);
      setShowNewOfferingModal(false);
      setShowNewContactModal(false);
    }
  }, [open]);


  const update = (patch: Partial<WizardState>) =>
    setState((s) => ({ ...s, ...patch }));

  const firstProblem = (n: 1 | 2 | 3): [GuardField, string] | null => {
    if (n === 1) {
      if (state.name.trim().length < 2) return ['name', 'Give the opportunity a name (min 2 characters).'];
      if (!state.accountId) return ['accountId', 'Pick the account this opportunity belongs to.'];
    }
    if (n === 2) {
      if (!state.serviceOfferingId) return ['serviceOfferingId', 'Pick what we are selling.'];
      if (!state.regionId) return ['regionId', 'Pick the region this deal belongs to.'];
      if (!state.value.trim() || Number(state.value) <= 0) {
        return ['value', 'Enter the expected deal value — a $0 deal cannot advance past Qualifying.'];
      }
    }
    if (n === 3) {
      if (!state.expectedClose) {
        return ['expectedClose', 'Set the expected close date — without it the deal lands in no forecast period.'];
      }
      const p = Number(state.probability);
      if (!(p >= 0 && p <= 100)) return ['expectedClose', 'Probability must be between 0 and 100.'];
    }
    return null;
  };

  const handleNext = () => {
    const problem = firstProblem(step);
    if (problem) { guard.block(problem[0], problem[1]); return; }
    guard.clear();
    setStep((s) => (s === 3 ? 3 : ((s + 1) as 1 | 2 | 3)));
  };
  const handleBack = () => setStep((s) => (s === 1 ? 1 : ((s - 1) as 1 | 2 | 3)));

  const handleSubmit = async () => {
    const firstBad = ([1, 2, 3] as const).find((n) => firstProblem(n) !== null);
    if (firstBad) {
      const problem = firstProblem(firstBad)!;
      setStep(firstBad);
      requestAnimationFrame(() => guard.block(problem[0], problem[1]));
      return;
    }
    guard.clear();
    setSubmitting(true);
    try {
      const body: Record<string, unknown> = {
        name: state.name.trim(),
        account_id: state.accountId,
        service_offering_id: state.serviceOfferingId,
        region_id: state.regionId,
        tcv_currency: state.currency,
        tcv_amount: Number(state.value),
        probability_pct: Number(state.probability),
        expected_close_date: state.expectedClose,
      };
      if (state.primaryContactId) {
        body.primary_contact_id = state.primaryContactId;
      }
      if (state.engagementType) {
        body.engagement_type = state.engagementType;
      }
      const saved = await OpportunitiesApi.create(body);
      const real = toOpportunity(saved as Record<string, unknown>);
      toast.success('Opportunity created');
      onCreated(real);
      onClose();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to create opportunity')
        : 'Failed to create opportunity';
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <>
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-2xl bg-card p-0 gap-0 overflow-hidden">
          <div
            aria-hidden
            className="pointer-events-none absolute -right-20 -top-20 h-64 w-64 rounded-full opacity-40 blur-3xl"
            style={{ background: 'radial-gradient(circle, hsl(var(--primary) / 0.4) 0%, transparent 60%)' }}
          />

          <div className="relative border-b border-border px-6 py-4">
            <DialogHeader>
              <DialogTitle className="text-lg font-bold leading-tight">New Opportunity</DialogTitle>
              <DialogDescription className="text-xs text-muted-foreground">Step {step} of 3 — {step === 1 ? 'Deal basics' : step === 2 ? 'Commercial' : 'Confidence & timeline'}</DialogDescription>
            </DialogHeader>
          </div>

          <div className="relative flex items-center gap-2 border-b border-border px-6 py-3">
            {([
              { n: 1 as const, label: 'Basics', icon: Briefcase },
              { n: 2 as const, label: 'Commercial', icon: DollarSign },
              { n: 3 as const, label: 'Confidence', icon: CalendarIcon },
            ]).map((p, i) => {
              const completed = step > p.n || (step === p.n && firstProblem(p.n) === null);
              const active = step === p.n;
              const PIcon = p.icon;
              return (
                <div key={p.n} className="flex flex-1 items-center gap-2">
                  <div className={`flex h-7 w-7 items-center justify-center rounded-full border text-xs font-semibold transition-colors ${
                    active
                      ? 'border-primary bg-primary text-primary-foreground'
                      : completed && step > p.n
                        ? 'border-success bg-success/20 text-success'
                        : 'border-border bg-muted/50 text-muted-foreground'
                  }`}>
                    {completed && step > p.n ? <Check className="h-3.5 w-3.5" /> : <PIcon className="h-3.5 w-3.5" />}
                  </div>
                  <div className={`text-xs font-medium ${active ? 'text-foreground' : 'text-muted-foreground'}`}>
                    {p.label}
                  </div>
                  {i < 2 && (
                    <div className={`flex-1 h-px ${step > p.n ? 'bg-success/40' : 'bg-border'}`} />
                  )}
                </div>
              );
            })}
          </div>

          <div className="relative px-6 py-5 min-h-[300px]">
            <AnimatePresence mode="wait">
              {step === 1 && (
                <motion.div
                  key="step1"
                  initial={{ opacity: 0, x: 16 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={{ opacity: 0, x: -16 }}
                  transition={{ duration: 0.18 }}
                  className="space-y-4"
                >
                  <AiHint
                    text="A clear deal name reads better in pipeline reports. Format: 'Service — Customer' (e.g. 'Cloud Migration — Acme')."
                  />
                  <Field label="Deal name" required icon={Tag}>
                    <input
                      value={state.name}
                      onChange={(e) => update({ name: e.target.value })}
                      placeholder="e.g. Cloud Migration — Acme"
                      {...guard.mark('name')}
                      className={cn(
                        'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20',
                        guard.bad('name'),
                      )}
                      autoFocus
                    />
                    <FieldError guard={guard} field="name" />
                  </Field>
                  <div className="grid grid-cols-2 gap-4">
                    <div>
                      <div className="mb-1 flex items-center justify-between">
                        <label className="flex items-center gap-1 text-xs font-medium text-muted-foreground">
                          <Building2 className="h-3 w-3" />
                          Account<span className="text-destructive">*</span>
                        </label>
                        <button
                          type="button"
                          onClick={() => setShowNewAccountModal(true)}
                          className="text-xs font-medium text-primary hover:underline"
                        >
                          + New account
                        </button>
                      </div>
                      <div {...guard.markGroup('accountId')} className={cn(guard.badGroup('accountId'))}>
                        <AccountPicker
                          value={state.accountId}
                          onChange={(id) => {
                            update({ accountId: id, primaryContactId: '' });
                          }}
                          reloadKey={accountPickerReloadKey}
                        />
                      </div>
                      <FieldError guard={guard} field="accountId" />
                    </div>
                    <Field label="Primary Contact" icon={UserIcon}>
                      <ContactPicker
                        accountId={state.accountId || null}
                        value={state.primaryContactId}
                        reloadKey={contactPickerReloadKey}
                        onChange={(id) => update({ primaryContactId: id })}
                        onAddNew={state.accountId ? () => setShowNewContactModal(true) : undefined}
                      />
                    </Field>
                  </div>
                </motion.div>
              )}

              {step === 2 && (
                <motion.div
                  key="step2"
                  initial={{ opacity: 0, x: 16 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={{ opacity: 0, x: -16 }}
                  transition={{ duration: 0.18 }}
                  className="space-y-4"
                >
                  <AiHint
                    text="Pick the region first — its default currency auto-fills below. Override only when the customer bills in a different currency."
                  />
                  <div className="grid grid-cols-2 gap-4">
                    <Field label="Service offering" required icon={Tag}>
                      <div {...guard.markGroup('serviceOfferingId')} className={cn(guard.badGroup('serviceOfferingId'))}>
                        <ServiceOfferingPicker
                          value={state.serviceOfferingId}
                          onChange={(id) => update({ serviceOfferingId: id })}
                          reloadKey={offeringPickerReloadKey}
                          onAddNew={canAddCatalogEntry(user?.role) ? () => setShowNewOfferingModal(true) : undefined}
                        />
                      </div>
                      <FieldError guard={guard} field="serviceOfferingId" />
                    </Field>
                    <Field label="Region" required icon={MapPin}>
                      <div {...guard.markGroup('regionId')} className={cn(guard.badGroup('regionId'))}>
                        <RegionPicker
                          value={state.regionId}
                          onChange={(id, opt) => {
                            const hint = opt?.hint ?? '';
                            const m = /Currency:\s*([A-Z]{3})/i.exec(hint);
                            update({ regionId: id, currency: m ? m[1] : state.currency });
                          }}
                          reloadKey={regionPickerReloadKey}
                          onAddNew={canAddRegion(user?.role) ? () => setShowNewRegionModal(true) : undefined}
                        />
                      </div>
                      <FieldError guard={guard} field="regionId" />
                    </Field>
                  </div>
                  <div className="grid grid-cols-3 gap-4">
                    <div className="col-span-2">
                      <Field label="Total Contract Value" required icon={DollarSign}>
                        <input
                          type="number"
                          min="0"
                          step="1000"
                          value={state.value}
                          onChange={(e) => update({ value: e.target.value })}
                          placeholder="e.g. 250000"
                          {...guard.mark('value')}
                          className={cn(
                            'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20',
                            guard.bad('value'),
                          )}
                        />
                        <FieldError guard={guard} field="value" />
                      </Field>
                    </div>
                    <Field label="Currency" icon={DollarSign}>
                      <input
                        list="opportunity-currency-suggestions"
                        value={state.currency}
                        onChange={(e) => update({ currency: e.target.value.toUpperCase() })}
                        maxLength={3}
                        placeholder="e.g. USD"
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm font-mono uppercase outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                      />
                      <datalist id="opportunity-currency-suggestions">
                        {CURRENCY_OPTIONS.map((c) => (
                          <option key={c.code} value={c.code}>{formatCurrencyOption(c)}</option>
                        ))}
                      </datalist>
                    </Field>
                  </div>
                  <Field label="Engagement type" icon={Briefcase}>
                    <select
                      value={state.engagementType}
                      onChange={(e) => update({ engagementType: e.target.value })}
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                    >
                      <option value="">Not set</option>
                      {ENGAGEMENT_TYPE_OPTIONS.map((o) => (
                        <option key={o.value} value={o.value}>{o.label}</option>
                      ))}
                    </select>
                  </Field>
                </motion.div>
              )}

              {step === 3 && (
                <motion.div
                  key="step3"
                  initial={{ opacity: 0, x: 16 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={{ opacity: 0, x: -16 }}
                  transition={{ duration: 0.18 }}
                  className="space-y-4"
                >
                  <AiHint
                    text="New deals start in Qualifying — advance the stage from the deal workspace as it progresses. Probability follows the stage (machine-owned going forward)."
                  />
                  <div className="hidden">
                    <Field label="Initial stage" required icon={Briefcase}>
                      <select
                        value={state.stage}
                        onChange={(e) => {
                          const next = e.target.value as Stage;
                          update({ stage: next, probability: String(DEFAULT_PROBABILITY[next]) });
                        }}
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                      >
                        {(Object.keys(STAGE_LABELS) as Stage[]).map((s) => (
                          <option key={s} value={s}>{STAGE_LABELS[s]}</option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Probability (%)" required icon={Percent}>
                      <input
                        type="number"
                        min="0"
                        max="100"
                        value={state.probability}
                        onChange={(e) => update({ probability: e.target.value })}
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                      />
                    </Field>
                  </div>
                  <Field label="Expected close date" required icon={CalendarIcon}>
                    <DateField
                      value={state.expectedClose}
                      onChange={(iso) => update({ expectedClose: iso })}
                      disablePast
                      guard={guard}
                      field="expectedClose"
                      data-testid="wizard-close-date"
                    />
                    <p className={`mt-1 text-xs ${state.expectedClose ? 'text-muted-foreground' : 'text-warning'}`}>
                      This date places the deal in a forecast period — without it
                      the deal is excluded from the forecast.
                    </p>
                  </Field>

                  <div className="mt-4 rounded-lg border border-border bg-muted/30 p-3 space-y-1.5">
                    <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                      <CheckCircle2 className="h-3 w-3 text-primary" />
                      Review
                    </p>
                    <ReviewLine label="Deal" value={state.name} />
                    <ReviewLine
                      label="Total Contract Value"
                      value={state.value ? formatCurrency(Number(state.value), (state.currency ?? 'USD') as Currency) : '—'}
                    />
                    <ReviewLine
                      label="Stage"
                      value={`${STAGE_LABELS[state.stage]} · ${state.probability}%`}
                    />
                    <ReviewLine label="Expected close" value={formatDate(state.expectedClose)} />
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          <div className="relative flex items-center justify-between border-t border-border px-6 py-4 bg-muted/20">
            <button
              onClick={step === 1 ? onClose : handleBack}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-medium hover:bg-accent transition-colors"
            >
              {step === 1 ? (
                <>Cancel</>
              ) : (
                <><ArrowLeft className="h-3.5 w-3.5" /> Back</>
              )}
            </button>
            {step < 3 ? (
              <button
                onClick={handleNext}
                
                className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-1.5 text-xs font-medium text-primary-foreground shadow-glow disabled:opacity-50 disabled:cursor-not-allowed"
              >
                Next <ArrowRight className="h-3.5 w-3.5" />
              </button>
            ) : (
              <button
                onClick={handleSubmit}
                disabled={submitting}
                className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-1.5 text-xs font-medium text-primary-foreground shadow-glow disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {submitting ? (
                  <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Creating…</>
                ) : (
                  <><Check className="h-3.5 w-3.5" /> Create opportunity</>
                )}
              </button>
            )}
          </div>
      </DialogContent>
    </Dialog>

    <AccountQuickCreateModal
      open={showNewAccountModal}
      defaultRegionId={state.regionId}
      onClose={() => setShowNewAccountModal(false)}
      onCreated={(acct) => {
        update({ accountId: acct.id, regionId: acct.regionId ?? state.regionId });
        setAccountPickerReloadKey((k) => k + 1);
      }}
    />

    <RegionQuickCreateModal
      open={showNewRegionModal}
      onClose={() => setShowNewRegionModal(false)}
      onCreated={(r) => {
        update({ regionId: r.id, currency: r.default_currency });
        setRegionPickerReloadKey((k) => k + 1);
      }}
    />

    <OfferingQuickCreateModal
      open={showNewOfferingModal}
      onClose={() => setShowNewOfferingModal(false)}
      onCreated={(off) => {
        update({ serviceOfferingId: off.id });
        setOfferingPickerReloadKey((k) => k + 1);
      }}
    />

    <ContactQuickCreateModal
      open={showNewContactModal}
      accountId={state.accountId}
      onClose={() => setShowNewContactModal(false)}
      onCreated={(c) => {
        update({ primaryContactId: c.id });
        setContactPickerReloadKey((k) => k + 1);
      }}
    />
    </>
  );
};


const Field = ({
  label,
  required,
  icon: Icon,
  children,
}: {
  label: string;
  required?: boolean;
  icon?: React.ComponentType<{ className?: string }>;
  children: React.ReactNode;
}) => (
  <div>
    <label className="mb-1 flex items-center gap-1 text-xs font-medium text-muted-foreground">
      {Icon && <Icon className="h-3 w-3" />}
      {label}{required && <span className="text-destructive">*</span>}
    </label>
    {children}
  </div>
);

const AiHint = ({ text }: { text: string }) => (
  <div className="flex items-start gap-2 rounded-lg border border-primary/15 bg-card dark:bg-primary/5 p-2.5">
    <Sparkles className="h-3.5 w-3.5 text-primary mt-0.5 shrink-0" />
    <p className="text-xs leading-relaxed text-foreground/80">{text}</p>
  </div>
);

const ReviewLine = ({ label, value }: { label: string; value: string }) => (
  <div className="flex items-center justify-between text-xs">
    <span className="text-muted-foreground">{label}</span>
    <span className="font-medium tabular-nums">{value || '—'}</span>
  </div>
);

export default OpportunityCreateWizard;
