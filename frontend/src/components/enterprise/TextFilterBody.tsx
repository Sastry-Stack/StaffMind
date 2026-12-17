import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

export const TextFilterBody = ({
  value,
  onChange,
  placeholder = 'Contains…',
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
}) => {
  const [draft, setDraft] = useState(value);
  const ref = useRef<HTMLInputElement>(null);

  useEffect(() => { setDraft(value); }, [value]);

  useEffect(() => { ref.current?.focus(); ref.current?.select(); }, []);

  const apply = () => { if (draft !== value) onChange(draft); };

  return (
    <div className="p-1">
      <Input
        ref={ref}
        value={draft}
        placeholder={placeholder}
        className="h-8 text-sm"
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); apply(); }
          if (e.key === 'Escape') setDraft(value);
        }}
        onBlur={apply}
      />
      <div className="mt-2 flex items-center justify-end gap-2 border-t border-border pt-2">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2.5 text-sm text-muted-foreground"
          onClick={() => { setDraft(''); onChange(''); }}
        >
          Clear
        </Button>
        <Button
          type="button"
          size="sm"
          className="h-7 px-3 text-sm"
          onClick={apply}
        >
          Apply
        </Button>
      </div>
    </div>
  );
};

export default TextFilterBody;
