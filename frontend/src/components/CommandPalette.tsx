import { useState, useEffect, useCallback, useMemo, useRef, useLayoutEffect, type RefObject } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Search, Radar, Cpu, Target, Zap, Briefcase, Users,
  Building, CalendarDays, BarChart3, TrendingUp, Bot, Settings,
  ArrowRight, Sun,
} from 'lucide-react';
import { Search as SearchApi, type SearchHit } from '@/lib/api/endpoints';

interface CommandItem {
  id: string;
  label: string;
  sublabel?: string;
  icon: any;
  action: () => void;
  category: string;
  keywords?: string[];
}

const hitHref = (h: SearchHit): string => {
  const id = encodeURIComponent(h.id);
  switch (h.type) {
    case 'account':     return `/accounts?account_id=${id}`;
    case 'contact':     return `/contacts?contact_id=${id}`;
    case 'lead':        return `/leads?lead_id=${id}`;
    case 'opportunity': return `/deals/${id}`;
    case 'activity':    return '/activities';
  }
};

export const __hitHref = hitHref;

const HIT_META: Record<SearchHit['type'], { label: string; icon: any }> = {
  opportunity: { label: 'Deals',      icon: Briefcase },
  contact:     { label: 'Contacts',   icon: Users },
  lead:        { label: 'Leads',      icon: Zap },
  account:     { label: 'Accounts',   icon: Building },
  activity:    { label: 'Activities', icon: CalendarDays },
};


export const CommandPalette = ({ anchorRef }: { anchorRef?: RefObject<HTMLElement | null> } = {}) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [loadingHits, setLoadingHits] = useState(false);
  const navigate = useNavigate();
  const requestSeq = useRef(0);

  const [pos, setPos] = useState<{ top: number; left: number; width: number } | null>(null);
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const rect = anchorRef?.current?.getBoundingClientRect();
      if (!rect) { setPos(null); return; }
      const width = Math.max(rect.width, 420);
      const left = Math.min(rect.left, window.innerWidth - width - 16);
      setPos({ top: rect.bottom + 8, left: Math.max(left, 16), width });
    };
    place();
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, [open, anchorRef]);

  const go = useCallback((path: string) => {
    navigate(path);
    setOpen(false);
    setQuery('');
  }, [navigate]);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query.trim()), 300);
    return () => clearTimeout(t);
  }, [query]);

  useEffect(() => {
    if (!open || debouncedQuery.length < 2) {
      setHits([]);
      setLoadingHits(false);
      return;
    }
    const mySeq = ++requestSeq.current;
    setLoadingHits(true);
    let cancelled = false;
    (async () => {
      try {
        const resp = await SearchApi.global(debouncedQuery, { limit_per_type: 5 });
        if (cancelled || mySeq !== requestSeq.current) return;
        setHits(resp.hits ?? []);
      } catch {
        if (cancelled || mySeq !== requestSeq.current) return;
        setHits([]);
      } finally {
        if (!cancelled && mySeq === requestSeq.current) setLoadingHits(false);
      }
    })();
    return () => { cancelled = true; };
  }, [open, debouncedQuery]);

  const navItems: CommandItem[] = useMemo(() => [
    { id: 'today', label: 'Today', icon: Sun, action: () => go('/today'), category: 'Pages', keywords: ['queue', 'front door', 'home'] },
    { id: 'mission-control', label: 'Mission Control', icon: Radar, action: () => go('/mission-control'), category: 'Pages', keywords: ['leadership', 'overview', 'exec'] },
    { id: 'ai-operations', label: 'AI Operations', icon: Cpu, action: () => go('/ai-agents'), category: 'Pages', keywords: ['agents', 'telemetry', 'ops', 'monitoring'] },
    { id: 'pipeline', label: 'Pipeline', icon: Target, action: () => go('/opportunities'), category: 'Pages', keywords: ['kanban', 'board', 'stages', 'opportunities'] },
    { id: 'leads', label: 'Leads', icon: Zap, action: () => go('/leads'), category: 'Pages', keywords: ['prospects', 'mql', 'sql'] },
    { id: 'opportunities', label: 'Opportunities', icon: Briefcase, action: () => go('/opportunities'), category: 'Pages', keywords: ['deals'] },
    { id: 'contacts', label: 'Contacts', icon: Users, action: () => go('/contacts'), category: 'Pages', keywords: ['people'] },
    { id: 'accounts', label: 'Accounts', icon: Building, action: () => go('/accounts'), category: 'Pages', keywords: ['companies'] },
    { id: 'activities', label: 'Activities', icon: CalendarDays, action: () => go('/activities'), category: 'Pages', keywords: ['tasks', 'calendar'] },
    { id: 'reports', label: 'Reports', icon: BarChart3, action: () => go('/reports'), category: 'Pages' },
    { id: 'forecasting', label: 'Forecasting', icon: TrendingUp, action: () => go('/forecasting'), category: 'Pages' },
    { id: 'ai', label: 'Ask StaffMind', icon: Bot, action: () => go('/ai-assistant'), category: 'Pages' },
    { id: 'settings', label: 'Settings', icon: Settings, action: () => go('/settings'), category: 'Pages' },
    { id: 'new-lead', label: 'Create New Lead', icon: Zap, action: () => go('/leads'), category: 'Actions', keywords: ['add'] },
    { id: 'new-opp', label: 'Create New Opportunity', icon: Briefcase, action: () => go('/opportunities'), category: 'Actions', keywords: ['add', 'deal'] },
    { id: 'ask-ai', label: 'Ask StaffMind', icon: Bot, action: () => go('/ai-assistant'), category: 'Actions', keywords: ['chat', 'query', 'assistant', 'ai'] },
  ], [go]);

  const entityItems: CommandItem[] = useMemo(() => {
    if (debouncedQuery.length < 2) return [];
    return hits.map((h): CommandItem => {
      const meta = HIT_META[h.type];
      return {
        id: `${h.type}-${h.id}`,
        label: h.title || h.subtitle || h.snippet || '(untitled)',
        sublabel: h.subtitle ?? h.snippet ?? undefined,
        icon: meta.icon,
        action: () => go(hitHref(h)),
        category: meta.label,
      };
    });
  }, [debouncedQuery, hits, go]);

  const filteredNav = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (q.length === 0) return navItems.filter(i => i.category === 'Pages' || i.category === 'Actions');
    return navItems.filter(item =>
      item.label.toLowerCase().includes(q) ||
      item.category.toLowerCase().includes(q) ||
      (item.keywords?.some(k => k.toLowerCase().includes(q)) ?? false)
    );
  }, [navItems, query]);

  const filtered: CommandItem[] = useMemo(() => {
    return query.trim().length === 0 ? filteredNav : [...filteredNav, ...entityItems];
  }, [filteredNav, entityItems, query]);

  const grouped = useMemo(() =>
    filtered.reduce<Record<string, CommandItem[]>>((acc, item) => {
      if (!acc[item.category]) acc[item.category] = [];
      acc[item.category].push(item);
      return acc;
    }, {}),
    [filtered],
  );

  useEffect(() => {
    setSelectedIndex(0);
  }, [query]);

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        setOpen(prev => !prev);
        setQuery('');
      }
      if (e.key === 'Escape') {
        setOpen(false);
        setQuery('');
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);

  useEffect(() => {
    if (!open) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex(i => Math.min(i + 1, filtered.length - 1));
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex(i => Math.max(i - 1, 0));
      }
      if (e.key === 'Enter' && filtered[selectedIndex]) {
        filtered[selectedIndex].action();
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [open, filtered, selectedIndex]);

  const isSearchingEntities = query.trim().length > 0 && loadingHits && entityItems.length === 0;

  return (
    <AnimatePresence>
      {open && pos && (
        <>
          <div
            className="fixed inset-0 z-[100]"
            onClick={() => { setOpen(false); setQuery(''); }}
          />
          <motion.div
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.12 }}
            style={{ top: pos.top, left: pos.left, width: pos.width }}
            className="fixed z-[101] overflow-hidden rounded-2xl border border-border bg-card shadow-2xl"
          >
            <div className="flex items-center gap-3 border-b border-border px-4 py-3">
              <Search className="h-5 w-5 text-muted-foreground" />
              <input
                autoFocus
                value={query}
                onChange={e => setQuery(e.target.value)}
                placeholder="Search deals, contacts, pages, actions..."
                className="flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
              />
              <kbd className="hidden rounded-md border border-border bg-muted px-2 py-0.5 text-xs font-mono text-muted-foreground sm:inline">ESC</kbd>
            </div>
            <div className="max-h-[60vh] overflow-y-auto p-2">
              {filtered.length === 0 ? (
                <div className="py-8 text-center text-sm text-muted-foreground">
                  {isSearchingEntities ? 'Searching…' : `No results found for "${query}"`}
                </div>
              ) : (
                Object.entries(grouped).map(([category, categoryItems]) => (
                  <div key={category} className="mb-2">
                    <div className="px-3 py-1.5 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                      {category}
                    </div>
                    {categoryItems.map(item => {
                      const globalIdx = filtered.indexOf(item);
                      const isSelected = globalIdx === selectedIndex;
                      return (
                        <button
                          key={item.id}
                          onClick={item.action}
                          onMouseEnter={() => setSelectedIndex(globalIdx)}
                          className={`flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm transition-colors ${
                            isSelected ? 'bg-primary/10 text-primary' : 'text-foreground hover:bg-accent'
                          }`}
                        >
                          <item.icon className="h-4 w-4 shrink-0 text-muted-foreground" />
                          <div className="min-w-0 flex-1">
                            <p className="truncate font-medium">{item.label}</p>
                            {item.sublabel && (
                              <p className="truncate text-xs text-muted-foreground">{item.sublabel}</p>
                            )}
                          </div>
                          {isSelected && <ArrowRight className="h-3 w-3 text-primary" />}
                        </button>
                      );
                    })}
                  </div>
                ))
              )}
            </div>
            <div className="flex items-center justify-between border-t border-border px-4 py-2 text-xs text-muted-foreground">
              <span>↑↓ Navigate · ↵ Select · ESC Close</span>
              <span>⌘K to toggle</span>
            </div>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  );
};
