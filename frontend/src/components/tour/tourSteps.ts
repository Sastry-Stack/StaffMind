/**
 * Product-tour content — PURE data + resolution rules, no React, no DOM.
 *
 * Two kinds of tour:
 *   • `app`  — the global chrome (nav, search, notifications, StaffMind, account).
 *              Runs once automatically for a first-time user.
 *   • a ROUTE tour — what THIS page is for and how to work it. Launched on
 *              demand from the header, because an existing user's problem is
 *              rarely the chrome; it's "what is this screen telling me?"
 *
 * Steps address the DOM through `data-tour="…"` attributes rather than CSS
 * classes or structure. A class is a styling decision that changes freely; a
 * data-tour hook is an explicit contract, so a refactor can't silently point a
 * tour at nothing.
 *
 * HONESTY RULE: a page with no authored tour offers none — no invented
 * "welcome!" filler. `tourForPath` returns null and the header says so.
 */

export type TourStep = {
  /** Value of the target's `data-tour` attribute. */
  target: string;
  title: string;
  body: string;
  /** Preferred placement; the engine flips/clamps if it won't fit. */
  placement?: 'top' | 'bottom' | 'left' | 'right';
  /** Navigate here before showing the step. Lets one tour span the whole app;
   *  a step with a route is kept during resolution even though its target
   *  cannot exist yet (see `resolveSteps`). */
  route?: string;
};

export type Tour = {
  id: string;
  /** Shown in the header menu and as the tour's heading. */
  label: string;
  steps: TourStep[];
};

/** The global chrome — the one tour a brand-new user gets automatically. */
export const APP_TOUR: Tour = {
  id: 'app',
  label: 'Get started: the basics',
  steps: [
    {
      target: 'nav-today',
      title: 'Today is your front door',
      body: 'Start here. It is a single ranked queue of the things that actually need you — approvals, deal risks, commitments — not a dashboard to interpret.',
      placement: 'right',
    },
    {
      target: 'nav-primary',
      title: 'Everything else is grouped by what it is',
      body: 'Sales, Customers, Revenue and Work. Records live under plain, entity-named links, so Leads is leads and Opportunities is deals.',
      placement: 'right',
    },
    {
      target: 'global-search',
      title: 'Jump anywhere',
      body: 'Search accounts, contacts, leads and deals by name. Press ⌘K / Ctrl+K from any screen.',
      placement: 'bottom',
    },
    {
      target: 'notifications',
      title: 'What changed while you were away',
      body: 'Approvals waiting on you and updates from your AI colleagues collect here.',
      placement: 'bottom',
    },
    {
      target: 'ask-staffmind',
      title: 'Ask StaffMind',
      body: 'Ask questions in plain language, or have it draft and act for you. Every action it takes is proposed first and executed only after you confirm.',
      placement: 'bottom',
    },
    {
      target: 'account-menu',
      title: 'You and your settings',
      body: 'Your profile, timezone and sign-out. You can restart this tour any time from the help button in the header.',
      placement: 'bottom',
    },
  ],
};

/** Page tours, keyed by route path. Add a route here to give it a tour. */
export const ROUTE_TOURS: Record<string, Tour> = {
  '/today': {
    id: 'today',
    label: 'Tour: Today',
    steps: [
      {
        target: 'today-queue',
        title: 'One ranked queue',
        body: 'The most important thing is first. Ranking is deterministic, not a black box — open "Why this ranking?" on any card to see the urgency, revenue and evidence behind its position.',
        placement: 'right',
      },
      {
        target: 'today-filters',
        title: 'Focus on one kind of work',
        body: 'Filter to approvals, risks or revenue when you want a single pass at one type. Counts show what is actually in your queue.',
        placement: 'bottom',
      },
      {
        target: 'today-rail',
        title: 'Your workspace',
        body: 'Your numbers and tasks alongside the queue. Use Customize to pin, hide or reorder these tiles.',
        placement: 'left',
      },
      {
        target: 'today-log-meeting',
        title: 'Log a meeting from anywhere',
        body: 'Paste notes from any call — Teams, phone, in person. StaffMind summarises it, turns commitments into tasks and drafts the follow-up for your approval.',
        placement: 'bottom',
      },
      {
        target: 'today-refresh',
        title: 'Refresh on demand',
        body: 'The queue refreshes when you return to the tab. Use this to pull it again immediately.',
        placement: 'bottom',
      },
      {
        target: 'staffmind-dock',
        title: 'Ask in place',
        body: 'StaffMind bar follows you here. Ask about anything on screen without leaving your queue.',
        placement: 'top',
      },
    ],
  },
  '/leads': {
    id: 'leads',
    label: 'Tour: Leads',
    steps: [
      { target: 'page-header', title: 'Leads are the top of the funnel',
        body: 'An enquiry that has not yet earned a place in pipeline. A lead becomes an Opportunity only by being promoted, never by silently turning into one.' },
      { target: 'page-kpis', title: 'How the funnel is actually performing',
        body: 'Volume, qualification and conversion for the period. Live counts over the whole population, not a sample.', placement: 'bottom' },
      { target: 'page-grid', title: 'Work the list',
        body: 'Filter, sort and select rows. Column choices and filters persist per user, so your view is the same tomorrow.', placement: 'top' },
    ],
  },
  '/opportunities': {
    id: 'opportunities',
    label: 'Tour: Opportunities',
    steps: [
      { target: 'page-header', title: 'Opportunities are real pipeline',
        body: 'Every deal carries a value, a stage and an owner. Stage moves are validated server-side, so pipeline cannot drift into an impossible state.' },
      { target: 'page-kpis', title: 'The pipeline numbers',
        body: 'Open value, weighted pipeline and win rate for the period, all computed from the one revenue Formula Library so they agree with Revenue Attainment.', placement: 'bottom' },
      { target: 'page-grid', title: 'Every deal, one list',
        body: 'Open a row for the full Deal Workspace. Closing happens there via Mark Won or Mark Lost, never by editing a stage dropdown.', placement: 'top' },
    ],
  },
  '/revenue-attainment': {
    id: 'revenue',
    label: 'Tour: Revenue Attainment',
    steps: [
      { target: 'page-header', title: 'Are we on track?',
        body: 'This page answers exactly one question: target versus what is actually booked for the fiscal period, on your org fiscal calendar rather than calendar quarters.' },
      { target: 'page-kpis', title: 'Four separate ledgers, never mixed',
        body: 'Target, Forecast, Booked and Actuals are distinct books shown side by side. They are never summed into one number, because that is how double-counting starts.', placement: 'bottom' },
    ],
  },
  '/forecasting': {
    id: 'forecast',
    label: 'Tour: Forecast',
    steps: [
      { target: 'page-header', title: 'What we expect to land',
        body: 'Forecast is a judgement, kept separate from what is already booked. The forecast call stays human: no agent commits a number on your behalf.' },
      { target: 'page-kpis', title: 'Coverage and gap',
        body: 'How much pipeline stands behind the target, and what is still to find. Thin coverage is called thin rather than dressed up.', placement: 'bottom' },
    ],
  },
  '/approvals': {
    id: 'approvals',
    label: 'Tour: Approvals',
    steps: [
      { target: 'page-header', title: 'Nothing acts without you',
        body: 'Every customer-visible or revenue-affecting action an agent proposes lands here first. Approving executes it through the governed engine and writes an audit row.' },
      { target: 'page-grid', title: 'Decide with the evidence in view',
        body: 'Each request shows what will happen, which record it touches and why it was raised. Rejecting requires a reason, so the audit trail is never just a no.', placement: 'top' },
    ],
  },
  '/activities': {
    id: 'activities',
    label: 'Tour: Activities',
    steps: [
      { target: 'page-header', title: 'Calls, meetings, notes and tasks',
        body: 'The record of what actually happened with customers, and what you committed to do next.' },
      { target: 'page-grid', title: 'Your follow-through',
        body: 'Tasks group into Overdue, Due today and Upcoming. Complete, reschedule or add a next step inline; every task stays anchored to a deal or lead, never orphaned.', placement: 'top' },
    ],
  },
};

/** The tour for a route, or null when that page has none authored yet.
 *  Exact match wins; dynamic routes fall back to a prefix match. */
export function tourForPath(pathname: string): Tour | null {
  const exact = ROUTE_TOURS[pathname];
  if (exact) return exact;
  const hit = PREFIX_TOURS.find((p) => pathname.startsWith(p.prefix));
  return hit ? (DYNAMIC_TOURS[hit.tourKey] ?? null) : null;
}

/** localStorage key for "this tour has been completed or skipped".
 *  Mirrors the `staffmind.*` convention already used by Day0Checklist. */
export const seenKey = (tourId: string) => `staffmind.tour.seen.${tourId}`;

/** Drop steps whose target isn't on screen.
 *
 *  Targets legitimately go missing: role-gating hides nav entries and panels,
 *  an empty queue renders no filter strip. Showing a step pointing at nothing
 *  would be worse than skipping it, so resolution is the engine's contract and
 *  is tested as such. `exists` is injected to keep this pure.
 */
export function resolveSteps(
  steps: TourStep[],
  exists: (target: string) => boolean,
): TourStep[] {
  // A step carrying a `route` is on ANOTHER page — its target legitimately does
  // not exist yet, so it must survive resolution and be judged after the
  // engine navigates (the engine skips it if the target never appears).
  return steps.filter((s) => !!s.route || exists(s.target));
}

/** Routes whose path is dynamic — matched by prefix, longest first.
 *  `/opportunities/:id` never equals a literal key, so exact-match lookup
 *  alone would tell the densest screen in the app it has no tour. */
const PREFIX_TOURS: { prefix: string; tourKey: string }[] = [
  { prefix: '/opportunities/', tourKey: 'deal' },
];

/** Tours for dynamic routes, referenced by PREFIX_TOURS. */
export const DYNAMIC_TOURS: Record<string, Tour> = {
  deal: {
    id: 'deal',
    label: 'Tour: Deal Workspace',
    steps: [
      { target: 'page-header', title: 'One canonical place per deal',
        body: 'Everything about this deal lives here. There is no second, divergent deal screen anywhere in the app.' },
    ],
  },
};

/** The COMPLETE app tour, which navigates as it goes.
 *
 *  Deliberately ONE step per destination: the job is orientation ("where do I go
 *  for what"), not a replay of each page tour. Every step names its route, so the
 *  engine drives navigation and the user only presses Next. */
export const FULL_APP_TOUR: Tour = {
  id: 'full-app',
  label: 'Complete app tour',
  steps: [
    { route: '/today', target: 'page-header', title: 'Today, start here',
      body: 'Your ranked queue of what needs you. If you open one screen a day, this is it.' },
    { route: '/today', target: 'staffmind-dock', title: 'Ask StaffMind, anywhere',
      body: 'Ask in plain language or have it draft and act. Actions are proposed first and executed only after you confirm.', placement: 'top' },
    { route: '/leads', target: 'page-header', title: 'Leads, the top of the funnel',
      body: 'Enquiries not yet in pipeline. Promoting one is an explicit, governed step.' },
    { route: '/opportunities', target: 'page-header', title: 'Opportunities, real pipeline',
      body: 'Deals with value, stage and owner. Open one for the full workspace.' },
    { route: '/accounts', target: 'page-header', title: 'Accounts, your customers',
      body: 'The companies you sell to and serve, with their contacts, documents and history.' },
    { route: '/revenue-attainment', target: 'page-header', title: 'Revenue, are we on track?',
      body: 'Target versus booked on your fiscal calendar. Four separate ledgers, never mixed into one number.' },
    { route: '/forecasting', target: 'page-header', title: 'Forecast, what we expect to land',
      body: 'Kept separate from what is already booked. The forecast call stays human.' },
    { route: '/activities', target: 'page-header', title: 'Activities, what happened and what is next',
      body: 'Calls, meetings and notes, plus the tasks you committed to.' },
    { route: '/approvals', target: 'page-header', title: 'Approvals, you stay in control',
      body: 'Every agent action touching a customer or revenue waits for a human decision here.' },
    { route: '/today', target: 'help', title: 'That is the tour',
      body: 'On any page, this button offers that page tour. You can replay this full tour from here whenever you like.', placement: 'bottom' },
  ],
};
