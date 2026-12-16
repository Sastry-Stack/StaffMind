/**
 * Enterprise Design System — barrel.
 *
 * The single import surface for StaffMind's shared UI language. Pages and future
 * surfaces (AI Operations Center, Admin Center, restyled pages) compose these
 * instead of hand-rolling headers, tables, badges, and states.
 *
 *   import { PageHeader, DataTable, StatusBadge } from '@/components/enterprise';
 */
export { toneClasses } from './tone';
export type { Tone, ToneClasses } from './tone';

export { PageHeader } from './PageHeader';
export type { PageHeaderProps, Breadcrumb } from './PageHeader';

export { SectionPanel } from './SectionPanel';
export type { SectionPanelProps } from './SectionPanel';

export { AiInsightsDrawer } from './AiInsightsDrawer';
export type { AiInsightsDrawerHandle } from './AiInsightsDrawer';

export { MetricCard } from './MetricCard';
export type { MetricCardProps } from './MetricCard';

export { InfoHint, InfoList } from './InfoHint';

export { StatusBadge } from './StatusBadge';
export type { StatusBadgeProps } from './StatusBadge';

export { RiskBadge, scoreToLevel } from './RiskBadge';
export type { RiskBadgeProps, RiskLevel } from './RiskBadge';

export { TrustIndicator, autonomyLevelLabel } from './TrustIndicator';
export type { TrustIndicatorProps, AutonomyLevel } from './TrustIndicator';

export { EvidencePill } from './EvidencePill';
export type { EvidencePillProps, EvidenceSource } from './EvidencePill';

export { AgentBadge } from './AgentBadge';
export type { AgentBadgeProps, AgentStatus } from './AgentBadge';

export { IntegrationStatusBadge } from './IntegrationStatusBadge';
export type { IntegrationStatusBadgeProps, IntegrationHealth } from './IntegrationStatusBadge';

export { ApprovalCard } from './ApprovalCard';
export type { ApprovalCardProps } from './ApprovalCard';

export { DataTable } from './DataTable';
export type { DataTableProps, Column, Pagination, SortState } from './DataTable';
export { EntityGrid } from './EntityGrid';
export type { EntityGridProps, EntityGridPage, GridFilterState } from './EntityGrid';
export {
  DateRangeFilter, DateRangeFacetBody, rangeForPreset, EMPTY_RANGE,
  encodeDateFacet, decodeDateFacet, dayAfter,
} from './DateRangeFilter';
export type { DateRangeValue } from './DateRangeFilter';
export { FacetFilter } from './FacetFilter';
export { TextFilterBody } from './TextFilterBody';
export { useRegionFacet } from './useRegionFacet';
export type { RegionFacetRow } from './useRegionFacet';
export type { FacetConfig, FacetOption } from './FacetFilter';
export { EntityPickerFacet } from './EntityPickerFacet';
export { EntityMultiFacet, describeSelection, rememberLabels } from './EntityMultiFacet';
export { POPOVER_FIT, popoverMaxHeight, dropdownMaxHeight } from './popoverFit';
export type { EntityOption as EntityFacetOption } from './EntityMultiFacet';
export {
  AmountFacet,
  AmountFacetBody,
  encodeAmount,
  decodeAmount,
  summarizeAmount,
} from './AmountFacet';
export type { AmountOp, AmountBounds, AmountFormat } from './AmountFacet';

export { AIActivityCard } from './AIActivityCard';
export type { AIActivityCardProps, AIActivityMetrics } from './AIActivityCard';

export { AIExplanationPanel } from './AIExplanationPanel';
export type { AIExplanationPanelProps, ExplanationFactor } from './AIExplanationPanel';

export { LoadingState, EmptyState, ErrorState, PermissionDenied } from './states';
export type {
  LoadingStateProps,
  EmptyStateProps,
  ErrorStateProps,
  PermissionDeniedProps,
} from './states';
