import { useMemo, useState } from 'react';
import { Clock } from 'lucide-react';
import { useAuth } from '@/contexts/AuthContext';
import { Auth } from '@/lib/api/endpoints';
import { Button } from '@/components/ui/button';
import { formatApiError } from '@/lib/api/formatError';

// "Auto" = no stored preference → the app uses the device's zone.
const AUTO = '__auto__';

const deviceZone = (): string => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
};

// All IANA zones the browser knows (grouped-by-region is overkill for a native
// select the user can type into). Falls back to a small common set on the rare
// engine without supportedValuesOf.
const allZones = (): string[] => {
  try {
    const fn = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] })
      .supportedValuesOf;
    const zones = fn ? fn('timeZone') : [];
    if (zones.length) return zones;
  } catch {
    /* fall through */
  }
  return ['UTC', 'America/New_York', 'America/Chicago', 'America/Los_Angeles', 'Europe/London', 'Asia/Kolkata', 'Australia/Sydney'];
};

// A live "right now it's …" preview in the chosen zone, without disturbing the
// global display state until the user saves.
const previewNow = (zone: string): string => {
  try {
    return new Intl.DateTimeFormat('en-US', {
      timeZone: zone,
      weekday: 'short',
      hour: 'numeric',
      minute: '2-digit',
      timeZoneName: 'short',
    }).format(new Date());
  } catch {
    return '—';
  }
};

/**
 * Personal preference: the timezone every date & time in the app is shown in.
 * Auto-detects the device zone by default; the user can override to any zone.
 * Timestamps are always stored in UTC — this only changes what YOU see.
 *
 * `embedded` drops the outer card + heading so the SAME component can render
 * inside a Dialog (the avatar-menu "Timezone" surface — reachable by every
 * role, not just admins) where the DialogTitle supplies the heading. One
 * canonical picker, two mount points (rule 12).
 */
export function TimezonePicker({ embedded = false }: { embedded?: boolean }) {
  const { user, updateTimeZonePref } = useAuth();
  const device = deviceZone();
  const zones = useMemo(allZones, []);
  const stored = user?.timezone ?? AUTO;

  const [choice, setChoice] = useState<string>(stored);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const effective = choice === AUTO ? device : choice;
  const dirty = choice !== stored;

  const onSave = async () => {
    setSaving(true);
    setSaved(false);
    setError(null);
    try {
      const tz = choice === AUTO ? null : choice;
      await Auth.updateMe({ timezone: tz });
      updateTimeZonePref(tz); // display layer + cached user → views re-render now
      setSaved(true);
    } catch (err) {
      setError(formatApiError(err, 'Could not save your timezone'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={embedded ? '' : 'rounded-xl border border-border bg-card p-5 shadow-sm'}>
      {!embedded && (
        <div className="flex items-center gap-2">
          <Clock className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold">Timezone</h3>
        </div>
      )}
      <p className={`text-xs text-muted-foreground${embedded ? '' : ' mt-1'}`}>
        All dates and times in the app are shown in this zone. Timestamps are always
        stored in UTC — this only changes what you see.
      </p>

      <div className="mt-4 flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs font-medium text-muted-foreground">
          Your timezone
          <select
            value={choice}
            onChange={(e) => {
              setChoice(e.target.value);
              setSaved(false);
            }}
            className="w-72 rounded-lg border border-input bg-background px-3 py-2 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring"
          >
            <option value={AUTO}>Auto — use my device ({device})</option>
            {zones.map((z) => (
              <option key={z} value={z}>
                {z.replace(/_/g, ' ')}
              </option>
            ))}
          </select>
        </label>

        <Button onClick={onSave} disabled={!dirty || saving}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </div>

      <p className="mt-3 text-xs text-muted-foreground">
        Right now it&apos;s <span className="font-medium text-foreground">{previewNow(effective)}</span>{' '}
        for you.
      </p>
      {saved && <p className="mt-1 text-xs text-emerald-600">Saved — times now show in {effective}.</p>}
      {error && <p className="mt-1 text-xs text-destructive">{error}</p>}
    </div>
  );
}
