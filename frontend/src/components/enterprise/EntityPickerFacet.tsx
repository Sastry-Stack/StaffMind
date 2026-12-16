/**
 * EntityPickerFacet — wraps any of the shared searchable pickers
 * (AccountPicker, UserPicker, …) so it can be used as a FacetConfig.render
 * override in EntityGrid. Fields with too many possible values for a plain
 * <select> (Account can be hundreds of rows) need type-ahead search instead
 * of a dropdown — but a FILTER, unlike a form field, must also be easy to
 * clear back to "no filter", which none of the pickers support on their
 * own (they're built for required-selection form fields). This adds that
 * one thing: an "×" that appears once a value is picked.
 */
import { X } from 'lucide-react';

export const EntityPickerFacet = ({
  value,
  onChange,
  children,
}: {
  value: string;
  onChange: (v: string) => void;
  /** Render-prop so the caller supplies whichever picker fits the field
   *  (AccountPicker, UserPicker, …) without this component knowing about it. */
  children: (props: { value: string; onChange: (id: string) => void }) => React.ReactNode;
}) => (
  <div className="flex items-center gap-1">
    <div className="min-w-[180px]">{children({ value, onChange })}</div>
    {value && (
      <button
        type="button"
        onClick={() => onChange('')}
        className="shrink-0 rounded p-1.5 text-muted-foreground hover:bg-accent hover:text-foreground"
        aria-label="Clear filter"
        title="Clear filter"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    )}
  </div>
);

export default EntityPickerFacet;
