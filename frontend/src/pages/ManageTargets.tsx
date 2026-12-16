/**
 * Manage Targets — the target-administration workflow, moved OFF the executive
 * Revenue Attainment dashboard (2026-07-12 UX surgery). Target setting,
 * cloning, editing, re-planning and the bulk plan grid live here, on their own
 * page, reached via Revenue Attainment → "Manage Targets".
 *
 * Frontend-only: reuses the exact same components and backend endpoints that
 * previously rendered inline on Revenue Attainment — no logic, API, or data
 * change. Role-gated (sales_manager / exec / org_admin / super_admin) both at
 * the route (App.tsx) and here as defence in depth.
 */
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import { PageHeader } from '@/components/enterprise';
import { FiscalPeriodPicker } from '@/components/shared/FiscalPeriodPicker';
import { useAuth } from '@/contexts/AuthContext';
import {
  TargetManagementSection,
  SetTargetsDialog,
  CloneFromPriorFiscalDialog,
} from './RevenueAttainment';

const currentFY = new Date().getFullYear();
const TARGET_MANAGER_ROLES = ['sales_manager', 'exec', 'org_admin', 'super_admin'];

const ManageTargets = () => {
  const [fiscalYear, setFiscalYear] = useState<number>(currentFY);
  const { user } = useAuth();
  const canManage = !!user && TARGET_MANAGER_ROLES.includes(user.role);

  if (!canManage) {
    // Route is already gated; this is defence in depth (honest, no dead UI).
    return (
      <div className="space-y-6">
        <PageHeader title="Manage Targets" description="Revenue planning — set and maintain quotas." />
        <div className="rounded-xl border border-dashed border-border bg-card px-6 py-14 text-center">
          <p className="text-sm font-medium">You don't have access to target administration</p>
          <p className="mt-1 text-xs text-muted-foreground">Ask an admin or sales leader for access.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Manage Targets"
        description="Revenue planning — set, clone, re-plan and maintain quotas for the fiscal year."
        actions={
          <>
            <Link
              to="/revenue-attainment"
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <ArrowLeft className="h-4 w-4" /> Revenue Attainment
            </Link>
            <FiscalPeriodPicker fiscalYear={fiscalYear} onFiscalYearChange={setFiscalYear} />
            <CloneFromPriorFiscalDialog fiscalYear={fiscalYear} />
            <SetTargetsDialog fiscalYear={fiscalYear} />
          </>
        }
      />
      <TargetManagementSection fiscalYear={fiscalYear} />
    </div>
  );
};

export default ManageTargets;
