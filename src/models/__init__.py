"""SQLAlchemy models — Phase 0 full data model.

All models live here so Alembic's autogenerate sees them.
Spec: docs/03-data-model.md.
"""

from src.models.account import Account, AccountStatus, RevenueBand  # noqa: F401
from src.models.action_intent import ActionIntent, IntentStatus  # noqa: F401
from src.models.activity_transcript import (  # noqa: F401
    ActionItem,
    ActionItemStatus,
    Activity,
    ActivityType,
    MeetingTranscript,
    RecordingProvider,
    TagApprovalStatus,
    TagType,
    TranscriptProcessed,
    TranscriptTag,
)
from src.models.adoption_event import AdoptionEvent  # noqa: F401
from src.models.agent_decision import (  # noqa: F401
    AgentDecision,
    CircuitState,
    HitlStatus,
    IntegrationHealth,
    Notification,
    NotificationChannel,
    NotificationStatus,
    TeamsChannel,
)
from src.models.agent_setting import AgentSetting  # noqa: F401
from src.models.approval_request import ApprovalRequest  # noqa: F401
from src.models.audit_log import AuditLog  # noqa: F401
from src.models.bookmark import Bookmark  # noqa: F401
from src.models.saved_view import (  # noqa: F401
    SavedView,
    SavedViewRecipientPref,
    SavedViewShare,
)
from src.models.bulk_import import BulkImportJob, BulkImportRow  # noqa: F401
from src.models.staffmind_session import StaffMindMessage, StaffMindSession  # noqa: F401
from src.models.contact import Contact  # noqa: F401
from src.models.customer_success_handoff import (  # noqa: F401
    CsHandoffStatus,
    CustomerSuccessHandoff,
)
from src.models.account_intelligence import AccountIntelligence  # noqa: F401
from src.models.deal_assessment import DealAssessment  # noqa: F401
from src.models.digest_subscription import DigestSubscription  # noqa: F401
from src.models.document import (  # noqa: F401
    Document,
    DocumentEntityType,
    DocumentStatus,
    DocumentStorageProvider,
)
from src.models.email_template import EmailTemplate  # noqa: F401
from src.models.goal import GoalAspiration, GoalStatus, OpportunityGoalTag  # noqa: F401
from src.models.industry_type import IndustryType  # noqa: F401
from src.models.knowledge_article import KnowledgeArticle  # noqa: F401
from src.models.lead import (  # noqa: F401
    Lead,
    LeadStatus,
    MqlStatus,
    SourceChannel,
    SqlStatus,
)
from src.models.lead_source import LeadSource  # noqa: F401
from src.models.lead_status_display import LeadStatusDisplay  # noqa: F401
from src.models.lead_sub_channel import LeadSubChannel  # noqa: F401
from src.models.migration_run import MigrationRun  # noqa: F401
from src.models.operations_review import OperationsReview  # noqa: F401
from src.models.opportunity import (  # noqa: F401
    ClosedLostReason,
    CloseOutcome,
    EngagementType,
    OppHeat,
    Opportunity,
    OpportunityPartner,
    OppStage,
    OppSubStatus,
    PartnerType,
)
from src.models.org_email_domain import OrgEmailDomain  # noqa: F401
from src.models.org_integration_config import (  # noqa: F401
    OrgIntegrationConfig,
    OrgWebhookEndpoint,
)
from src.models.organization import Organization  # noqa: F401
from src.models.quote import Quote, QuoteStatus  # noqa: F401
from src.models.region import Region  # noqa: F401
from src.models.revenue_actual import RevenueActual  # noqa: F401
from src.models.revenue_review import RevenueReview, RevenueSnapshot  # noqa: F401
from src.models.sales_pairing import SalesPairing  # noqa: F401
from src.models.service_offering import ServiceOffering  # noqa: F401
from src.models.sister_partner import RestrictedPartner, SisterCompany  # noqa: F401
from src.models.sow_claim import (  # noqa: F401
    ClaimArtefactStatus,
    ClaimRedlineState,
    ClaimStatusSurface,
    SowReference,
)
from src.models.target_bob_forecast import (  # noqa: F401
    BobSnapshot,
    DownSizeEvent,
    GtmTarget,
    SalesForecast,
)
from src.models.today_dismissal import TodayDismissal  # noqa: F401
from src.models.today_layout import TodayLayout  # noqa: F401
from src.models.user import User, UserRegion, UserRole  # noqa: F401
from src.models.requirement import (  # noqa: F401
    Requirement,
    RequirementPosition,
    RequirementRole,
    RequirementRoleEvent,
    RoleAssignment,
    StaffingBenchmark,
)
from src.models.research import (  # noqa: F401
    ResearchCompetitor,
    ResearchCost,
    ResearchFact,
    ResearchItem,
    ResearchRun,
    ResearchSubject,
    ResearchView,
)

# Registers the division-scoping session events (src/db/division_scope.py).
# Imported here because every process that touches the ORM — API, worker,
# beat, tests — imports the models first.
import src.db.division_scope  # noqa: E402,F401
