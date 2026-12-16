/**
 * Company details for a NEW-company lead: website, industry, staff, city,
 * country. ONE component for the create form and the edit drawer (rule 12),
 * rendered only in the new-company branch (rule 11) — a lead against an
 * existing account never shows these; the account holds them.
 *
 * Industry is the same catalog picker the account form uses. Country is stored
 * as ISO 3166-1 alpha-2 (the lead column is String(2)); the account service
 * normalises it to the canonical name on conversion.
 */
import { IndustryTypePicker } from '@/components/pickers';
import { COUNTRIES } from '@/lib/countries';

export type LeadCompanyValues = {
  website: string;
  industryTypeId: string;
  employeeCount: string;
  city: string;
  country: string;
};

export const EMPTY_LEAD_COMPANY: LeadCompanyValues = {
  website: '', industryTypeId: '', employeeCount: '', city: '', country: '',
};

const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'mb-1 block text-xs font-medium text-muted-foreground';

export const LeadCompanyFields = ({
  values, onChange,
}: {
  values: LeadCompanyValues;
  onChange: (patch: Partial<LeadCompanyValues>) => void;
}) => (
  <div className="space-y-3" data-testid="lead-company-fields">
    <div className="grid grid-cols-2 gap-3">
      <div>
        <label className={lbl}>Website</label>
        <input value={values.website} onChange={(e) => onChange({ website: e.target.value })}
          placeholder="https://company.com" className={inp} />
      </div>
      <div>
        <label className={lbl}>Industry</label>
        <IndustryTypePicker value={values.industryTypeId}
          onChange={(id) => onChange({ industryTypeId: id })} />
      </div>
    </div>
    <div className="grid grid-cols-3 gap-3">
      <div>
        <label className={lbl}>Employees</label>
        <input type="number" min={0} value={values.employeeCount}
          onChange={(e) => onChange({ employeeCount: e.target.value })}
          placeholder="Staff" className={inp} />
      </div>
      <div>
        <label className={lbl}>Headquarters city</label>
        <input value={values.city} onChange={(e) => onChange({ city: e.target.value })}
          placeholder="City" className={inp} />
      </div>
      <div>
        <label className={lbl}>Country</label>
        <select value={values.country} onChange={(e) => onChange({ country: e.target.value })}
          className={inp}>
          <option value="">Select a country</option>
          {COUNTRIES.map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}
        </select>
      </div>
    </div>
  </div>
);
