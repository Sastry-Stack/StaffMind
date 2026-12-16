/**
 * The org's settings, read once and shared (one query key for every caller —
 * the Settings page edits the same cache entry).
 *
 * `useResearchEnabled` is the switch every company-research surface checks
 * before it renders anything: false while loading, on error, and while off, so
 * a research button never flashes on and never shows for an org that has not
 * turned research on (the API 404s every research route in that case anyway).
 */
import { OrgSettings, type OrgSettingsRow } from '@/lib/api/endpoints';
import { useRemoteData, type RemoteState } from '@/lib/api/useRemoteData';

export const ORG_SETTINGS_KEY = ['org', 'settings'] as const;

export function useOrgSettings(): RemoteState<OrgSettingsRow> {
  return useRemoteData<OrgSettingsRow>([...ORG_SETTINGS_KEY], OrgSettings.get, {
    isEmpty: () => false,
  });
}

export function useResearchEnabled(): boolean {
  const state = useOrgSettings();
  return (state.status === 'ok' || state.status === 'partial')
    && state.data.research_available === true;
}
