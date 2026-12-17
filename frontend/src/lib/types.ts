import type { Currency } from './format';

export type LeadStatus =
  | 'new'
  | 'attempting_contact'
  | 'engaged'
  | 'qualified'
  | 'converted'
  | 'disqualified';

export type LeadMqlStatus =
  | 'pending'
  | 'agent_recommended'
  | 'approved'
  | 'rejected'
  | 'not_applicable';

export type LeadSqlStatus = 'pending' | 'approved' | 'rejected';

export interface Lead {
  id: string;
  name: string;
  company: string;
  email: string;
  phone: string;
  source: string;
  status: LeadStatus;
  mqlStatus: LeadMqlStatus;
  sqlStatus: LeadSqlStatus;
  score: number | null;
  mqlScoredAt?: string | null;
  mqlApprovedAt?: string | null;
  mqlApprovedBy?: string | null;
  sqlApprovedAt?: string | null;
  sqlApprovedBy?: string | null;
  assignedTo: string;
  createdAt: string;
  lastActivity: string;
  value: number;
  currency?: string | null;
  region: string;
  regionId?: string;
  engagementType?: string | null;
  subChannel?: string | null;
  accountId?: string | null;
  primaryContactId?: string | null;
  ownerUserId?: string;
  firstContactAt?: string | null;
  accountName?: string | null;
  primaryContactName?: string | null;
  ownerName?: string | null;
  regionName?: string | null;
  bantState?: Record<string, boolean> | null;
  convertedOpportunityId?: string | null;
  contactFirstName?: string | null;
  contactLastName?: string | null;
  contactTitle?: string | null;
  description?: string | null;
  companyWebsite?: string | null;
  companyIndustryTypeId?: string | null;
  companyEmployeeCount?: number | null;
  companyCity?: string | null;
  companyCountry?: string | null;
}

export interface Opportunity {
  id: string;
  shortId: string;
  name: string;
  company: string;
  value: number;
  currency: Currency;
  stage:
    | 'qualifying'
    | 'developing'
    | 'proposing'
    | 'closing'
    | 'closed_won'
    | 'closed_lost'
    | 'prospecting'
    | 'qualification'
    | 'discovery'
    | 'solution_design'
    | 'proposal'
    | 'negotiation';
  wonProvisional?: boolean;
  wonAmount?: number;
  wonCurrency?: Currency;
  wonAmountSource?: string;
  hasPromise?: boolean;
  probability: number;
  owner: string;
  team: string[];
  serviceLine: string;
  serviceOfferingId?: string;
  additionalServiceOfferings?: { id: string; name: string }[];
  expectedClose: string;
  createdAt: string;
  lastActivity: string;
  region: string;
  regionId?: string;
  accountId?: string;
  contacts: string[];
  primaryContactId?: string | null;
  ownerUserId?: string | null;
  engagementType?: string | null;
  primaryContactName?: string | null;
  daysInStage: number;
  notes: string;
  heat?: 'hot' | 'warm' | 'cold' | string;
  originatingLeadId?: string | null;
  closedWonReasons?: string[];
  closedWonNotes?: string | null;
  closedLostReason?: string | null;
  closedLostCompetitor?: string | null;
  closedLostNotes?: string | null;
  competitorIntel?: string | null;
  clmStatus?: ClmStatus | null;
}

export interface ClmStatus {
  ndaStatus: string | null;
  msaStatus: string | null;
  sowStatus: string | null;
  redlineState: string | null;
  lastSyncedAt: string | null;
}

export interface Contact {
  id: string;
  name: string;
  title: string;
  company: string;
  email: string;
  phone: string;
  avatar: string;
  role: 'decision-maker' | 'influencer' | 'champion' | 'blocker' | 'user';
  isPrimary?: boolean;
  linkedinUrl?: string | null;
  notes?: string | null;
  lastInteraction: string;
  opportunities: number;
  region: string;
  createdAt?: string;
  ownerUserId?: string | null;
  ownerName?: string | null;
  accountId?: string | null;
  accountName?: string | null;
  lastActivityAt?: string | null;
  leadStatus?: string | null;
  leadStatusLabel?: string | null;
  lifecycleStage?: string | null;
  contactLeadStatus?: string | null;
  preferredChannel?: string | null;
  lastInteractionAt?: string | null;
}

export interface Activity {
  id: string;
  type: 'call' | 'email' | 'meeting' | 'note' | 'task' | 'deal-update';
  title: string;
  description: string;
  date: string;
  user: string;
  relatedTo: string;
  relatedLink: { kind: 'requirement' | 'opportunity' | 'lead' | 'account' | 'contact'; id: string; label: string } | null;
  accountId?: string | null;
  contactId?: string | null;
  leadId?: string | null;
  opportunityId?: string | null;
  status: 'completed' | 'pending' | 'overdue';
}

export interface Account {
  id: string;
  name: string;
  industry?: string;
  region?: string;
  size?: string;
  health?: 'healthy' | 'at-risk' | 'critical';
  revenue?: number;
  opportunities?: number;
  contacts?: number;
}

export interface SalesTarget {
  region: string;
  target: number;
  achieved: number;
  pipeline: number;
  deals: number;
}

export interface TeamMember {
  id: string;
  name: string;
  role: string;
  avatar: string;
  region: string;
  deals: number;
  revenue: number;
  target: number;
  winRate: number;
}

export type { Currency };
