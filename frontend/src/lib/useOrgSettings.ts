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
