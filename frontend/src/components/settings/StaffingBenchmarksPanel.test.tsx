/**
 * Settings → Staffing benchmarks (AE ramp).
 *
 * Pinned: the panel shows the saved config; an edit is saved as the WHOLE
 * config (the endpoint is a PUT); a bad value is refused ON its box without a
 * request; a server 422 lands on the box its `details.field` names; a viewer
 * who may not save gets a read-only form with the reason; Reset fills the
 * defaults and still waits for Save.
 */
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: { benchmarks: vi.fn(), saveBenchmarks: vi.fn() },
}));

import { StaffingBenchmarksPanel } from './StaffingBenchmarksPanel';
import {
  Staffing,
  type StaffingBenchmarkConfig,
  type StaffingBenchmarksResponse,
} from '@/lib/api/endpoints';
import { toast } from 'sonner';

const api = Staffing as unknown as Record<string, ReturnType<typeof vi.fn>>;

const cohort = (over: Partial<StaffingBenchmarkConfig['cohorts']['days_1_90']> = {}) => ({
  net_new_meetings_per_week: [2, 4] as [number, number | null],
  interviews_per_month: [1, null] as [number, number | null],
  interviews_from_day: 30,
  deals_per_month: [0, 1] as [number, number | null],
  flag_days_no_net_new: 14,
  flag_days_no_interview: null,
  flag_interview_after_day: 60,
  flag_days_no_deal: null,
  ...over,
});

const config = (winOffer = 80): StaffingBenchmarkConfig => ({
  cohorts: { days_1_90: cohort(), days_91_180: cohort({ flag_days_no_deal: 90 }), days_181_plus: cohort() },
  win_pct: { leads: 10, released: 25, interviews: 45, offer: winOffer },
  targets: { weekly_gp_per_week: 50000, hiring_fees_per_quarter: null, sow_profit_per_quarter: 200000 },
  alerts: {
    role_aging_days: 7, feedback_stall_days: 5, rolloff_days: 30,
  },
});

const response = (over: Partial<StaffingBenchmarksResponse> = {}): StaffingBenchmarksResponse => ({
  config: config(),
  defaults: config(75),
  is_default: false,
  updated_at: '2026-12-01T10:00:00Z',
  updated_by_name: 'Priya Head',
  cohorts: [
    { key: 'days_1_90', label: 'Days 1–90' },
    { key: 'days_91_180', label: 'Days 91–180' },
    { key: 'days_181_plus', label: 'Days 181+' },
  ],
  can_edit: true,
  ...over,
});

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

beforeEach(() => {
  vi.clearAllMocks();
  api.benchmarks.mockResolvedValue(response());
  api.saveBenchmarks.mockImplementation(async (c: StaffingBenchmarkConfig) => response({ config: c }));
});

const input = (field: string) => screen.getByTestId(`bench-${field}`) as HTMLInputElement;

describe('StaffingBenchmarksPanel', () => {
  it('loads the saved config into the form', async () => {
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('staffing-benchmarks-panel');
    expect(input('win_pct.offer').value).toBe('80');
    expect(input('days_1_90.net_new_meetings_per_week.min').value).toBe('2');
    // An open-ended range and a switched-off flag both show as empty boxes.
    expect(input('days_1_90.interviews_per_month.max').value).toBe('');
    expect(input('days_1_90.flag_days_no_interview').value).toBe('');
    expect(input('days_91_180.flag_days_no_deal').value).toBe('90');
    expect(screen.getByTestId('benchmarks-provenance')).toHaveTextContent(/Last changed by Priya Head/);
  });

  it('saves the WHOLE config after an edit', async () => {
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('staffing-benchmarks-panel');
    fireEvent.change(input('win_pct.offer'), { target: { value: '90' } });
    fireEvent.click(screen.getByTestId('btn-benchmarks-save'));
    await waitFor(() => expect(api.saveBenchmarks).toHaveBeenCalledTimes(1));
    const expected = config();
    expected.win_pct.offer = 90;
    expect(api.saveBenchmarks).toHaveBeenCalledWith(expected);
  });

  it('refuses 140% on the field without calling the API', async () => {
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('staffing-benchmarks-panel');
    fireEvent.change(input('win_pct.offer'), { target: { value: '140' } });
    const save = screen.getByTestId('btn-benchmarks-save');
    expect(save).not.toBeDisabled();
    fireEvent.click(save);
    await waitFor(() => expect(input('win_pct.offer')).toHaveAttribute('aria-invalid', 'true'));
    expect(toast.error).toHaveBeenCalledWith('Must be between 0 and 100.');
    expect(api.saveBenchmarks).not.toHaveBeenCalled();
  });

  it('refuses an upper target below the lower one on the upper box', async () => {
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('staffing-benchmarks-panel');
    fireEvent.change(input('days_1_90.deals_per_month.max'), { target: { value: '' } });
    fireEvent.change(input('days_1_90.deals_per_month.min'), { target: { value: '3' } });
    fireEvent.change(input('days_1_90.deals_per_month.max'), { target: { value: '2' } });
    fireEvent.click(screen.getByTestId('btn-benchmarks-save'));
    await waitFor(() =>
      expect(input('days_1_90.deals_per_month.max')).toHaveAttribute('aria-invalid', 'true'),
    );
    expect(api.saveBenchmarks).not.toHaveBeenCalled();
  });

  it('puts a server 422 on the box its details.field names', async () => {
    api.saveBenchmarks.mockRejectedValue({
      response: {
        status: 422,
        data: { error: { message: 'Must be between 0 and 999.', details: { field: 'days_91_180.flag_days_no_deal' } } },
      },
    });
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('staffing-benchmarks-panel');
    fireEvent.click(screen.getByTestId('btn-benchmarks-save'));
    await waitFor(() =>
      expect(input('days_91_180.flag_days_no_deal')).toHaveAttribute('aria-invalid', 'true'),
    );
    expect(input('days_1_90.flag_days_no_deal')).toHaveAttribute('aria-invalid', 'false');
    expect(toast.error).toHaveBeenCalledWith('Must be between 0 and 999.');
  });

  it('is read-only, with the reason, when the viewer cannot edit', async () => {
    api.benchmarks.mockResolvedValue(response({ can_edit: false }));
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('staffing-benchmarks-panel');
    expect(screen.getByTestId('benchmarks-read-only')).toHaveTextContent(/Head of Operations or an administrator/);
    expect(input('win_pct.offer')).toBeDisabled();
    expect(input('alerts.rolloff_days')).toBeDisabled();
    expect(screen.queryByTestId('btn-benchmarks-save')).not.toBeInTheDocument();
    expect(screen.queryByTestId('btn-benchmarks-reset')).not.toBeInTheDocument();
  });

  it('Reset fills the defaults and still waits for Save', async () => {
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('staffing-benchmarks-panel');
    fireEvent.click(screen.getByTestId('btn-benchmarks-reset'));
    expect(input('win_pct.offer').value).toBe('75');
    expect(api.saveBenchmarks).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('btn-benchmarks-save'));
    await waitFor(() => expect(api.saveBenchmarks).toHaveBeenCalledWith(config(75)));
  });

  it('saves money targets as whole dollars, separators allowed, empty = no target', async () => {
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('bench-money-targets');
    expect(input('targets.weekly_gp_per_week')).toHaveValue('50000');
    expect(input('targets.hiring_fees_per_quarter')).toHaveValue('');
    fireEvent.change(input('targets.hiring_fees_per_quarter'), { target: { value: '$150,000' } });
    fireEvent.change(input('targets.sow_profit_per_quarter'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('btn-benchmarks-save'));
    await waitFor(() => expect(api.saveBenchmarks).toHaveBeenCalledTimes(1));
    const expected = config();
    expected.targets = { weekly_gp_per_week: 50000, hiring_fees_per_quarter: 150000, sow_profit_per_quarter: null };
    expect(api.saveBenchmarks).toHaveBeenCalledWith(expected);
  });

  it('refuses a money target that is not a whole number, on its box', async () => {
    render(<StaffingBenchmarksPanel />);
    await screen.findByTestId('bench-money-targets');
    fireEvent.change(input('targets.weekly_gp_per_week'), { target: { value: '12.5k' } });
    fireEvent.click(screen.getByTestId('btn-benchmarks-save'));
    await waitFor(() => expect(input('targets.weekly_gp_per_week')).toHaveAttribute('aria-invalid', 'true'));
    expect(api.saveBenchmarks).not.toHaveBeenCalled();
  });

  it('says when the defaults are in use', async () => {
    api.benchmarks.mockResolvedValue(response({ is_default: true, updated_at: null, updated_by_name: null }));
    render(<StaffingBenchmarksPanel />);
    expect(await screen.findByTestId('benchmarks-provenance')).toHaveTextContent('Using the default values.');
  });
});
