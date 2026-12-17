import { X } from 'lucide-react';

export const EntityPickerFacet = ({
  value,
  onChange,
  children,
}: {
  value: string;
  onChange: (v: string) => void;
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
