/**
 * AccountDedupWarning — the ONE "possible duplicates" advisory for account
 * creation (CLAUDE.md rule 12). `useAccountDedup(name)` debounces the typed
 * name and asks POST /accounts/dedup-check (pg_trgm fuzzy match, org-scoped,
 * threshold from org settings); the panel lists near-matches with their
 * similarity so the user can stop before minting "Acme Inc" next to "Acme".
 *
 * ADVISORY, not blocking — the server still hard-rejects exact
 * normalized-name matches (409). This closes the fuzzy gap ("Acme" vs
 * "Acme Inc.") that exact matching can't see. Check failures degrade to
 * silence (never block a create on a hint round-trip).
 */
import { useEffect, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import { Accounts as AccountsApi } from '@/lib/api/endpoints';

export interface DedupCandidate {
  id: string;
  name: string;
  similarity: number;
}

export const useAccountDedup = (name: string, enabled = true): DedupCandidate[] => {
  const [candidates, setCandidates] = useState<DedupCandidate[]>([]);

  useEffect(() => {
    const q = name.trim();
    if (!enabled || q.length < 3) { setCandidates([]); return; }
    let cancelled = false;
    const t = setTimeout(async () => {
      try {
        const resp = (await AccountsApi.dedupCheck(q)) as {
          candidates?: Array<{ id?: string; name?: string; similarity?: number }>;
        };
        if (cancelled) return;
        setCandidates((resp.candidates ?? [])
          .filter((c): c is { id: string; name: string; similarity: number } =>
            typeof c.id === 'string' && typeof c.name === 'string' && typeof c.similarity === 'number')
          .map((c) => ({ id: c.id, name: c.name, similarity: c.similarity })));
      } catch {
        if (!cancelled) setCandidates([]); // advisory only — never block on it
      }
    }, 400);
    return () => { cancelled = true; clearTimeout(t); };
  }, [name, enabled]);

  return candidates;
};

export const AccountDedupWarning = ({ candidates }: { candidates: DedupCandidate[] }) => {
  if (candidates.length === 0) return null;
  return (
    <div className="rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-sm">
      <p className="mb-1 flex items-center gap-1.5 font-medium text-warning">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
        Possible duplicate{candidates.length === 1 ? '' : 's'} — this account may already exist
      </p>
      <ul className="space-y-0.5 text-xs text-muted-foreground">
        {candidates.slice(0, 5).map((c) => (
          <li key={c.id} className="flex items-baseline justify-between gap-2">
            <span className="truncate font-medium text-foreground">{c.name}</span>
            <span className="shrink-0 tabular-nums">{Math.round(c.similarity * 100)}% similar</span>
          </li>
        ))}
      </ul>
      <p className="mt-1 text-xs text-muted-foreground">
        Check before creating — duplicate accounts split pipeline and revenue history.
      </p>
    </div>
  );
};

export default AccountDedupWarning;
