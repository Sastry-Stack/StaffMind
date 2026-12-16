import { useState, useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { motion, useScroll, useTransform } from 'framer-motion';
import { ThemeToggle } from '../components/layout/ThemeToggle';
import LoginModal from '../components/LoginModal';
import { useAuth } from '../contexts/AuthContext';
import { useDocumentTitle } from '../hooks/useDocumentTitle';
import {
  ArrowRight, Target, Users, Bot,
  Shield, TrendingUp, CheckCircle2, ChevronRight,
  Menu, X, Sparkles,
  Brain, LineChart, Layers, ArrowUpRight, Play, Check,
  Minus, AlertTriangle, Rocket, Clock,
} from 'lucide-react';
import { BRAND_NAME } from '@/lib/brand';

const features = [
  { icon: Brain, title: 'Ask StaffMind', desc: 'A conversational AI teammate that answers from your own revenue data with cited evidence — and drafts the follow-up, holding it for your approval', gradient: 'from-primary to-[hsl(199,89%,48%)]' },
  { icon: Bot, title: 'Autonomous Operations', desc: 'A nightly AI cycle reviews the entire book of business and escalates only what genuinely matters — each alert with its reason and evidence', gradient: 'from-[hsl(152,69%,31%)] to-[hsl(172,66%,40%)]' },
  { icon: LineChart, title: 'Revenue Intelligence', desc: 'An executive briefing on attainment, gap, coverage, and concentration — plus what-if scenarios, every number computed once in one Formula Library', gradient: 'from-[hsl(32,95%,44%)] to-[hsl(15,80%,50%)]' },
  { icon: Target, title: 'Deal Coach', desc: 'AI reads every deal for risk using deterministic signals and narrates what it finds — event-driven, so it surfaces changes without nagging', gradient: 'from-[hsl(350,65%,55%)] to-[hsl(330,65%,60%)]' },
  { icon: Shield, title: 'Governed AI Execution', desc: 'Every AI action flows approve → execute → audit → undo. Customer-visible actions always require a human. Nothing ever auto-sends', gradient: 'from-primary to-[hsl(199,89%,48%)]' },
  { icon: Layers, title: 'Opportunity & Customer Workspaces', desc: 'One composed 360° view per deal and account — a living timeline, explained health where every score equals the sum of its evidence, and renewal intelligence', gradient: 'from-[hsl(32,95%,44%)] to-[hsl(15,80%,50%)]' },
];

const stats = [
  { value: 40, suffix: '%', label: 'Faster Deal Closure', desc: 'Average time reduction' },
  { value: 3, suffix: 'x', label: 'Pipeline Visibility', desc: 'Compared to legacy systems' },
  { value: 60, suffix: '%', label: 'Less Manual Entry', desc: 'AI auto-fill & enrichment' },
  { value: 99.9, suffix: '%', label: 'Uptime SLA', desc: 'Enterprise reliability' },
];

const comparisonRows = [
  { feature: 'AI-First Assistant (Ask StaffMind)', pinacca: true, legacy: false },
  { feature: 'Autonomous Operations', pinacca: true, legacy: false },
  { feature: 'Governed AI Execution (approve → audit → undo)', pinacca: true, legacy: false },
  { feature: 'Revenue Intelligence & What-If Scenarios', pinacca: true, legacy: 'partial' },
  { feature: 'Explained Deal Health', pinacca: true, legacy: false },
  { feature: 'AI Deal Coach', pinacca: true, legacy: false },
  { feature: 'Revenue Planning & Forecasting', pinacca: true, legacy: 'partial' },
  { feature: 'Pipeline Management', pinacca: true, legacy: true },
  { feature: 'Contact Management', pinacca: true, legacy: true },
  { feature: 'Setup Time', pinacca: 'Minutes', legacy: 'Months' },
];

const industries = [
  'Financial Services', 'Manufacturing', 'Technology', 'Energy', 'Professional Services',
];

const AnimatedCounter = ({ value, suffix }: { value: number; suffix: string }) => {
  const [count, setCount] = useState(0);
  useEffect(() => {
    let start = 0;
    const end = value;
    const duration = 2000;
    const step = (end / duration) * 16;
    const timer = setInterval(() => {
      start += step;
      if (start >= end) {
        setCount(end);
        clearInterval(timer);
      } else {
        setCount(Math.round(start * 10) / 10);
      }
    }, 16);
    return () => clearInterval(timer);
  }, [value]);
  return <>{count}{suffix}</>;
};

const Landing = () => {
  useDocumentTitle('AI-Native Revenue Operating System');
  const [mobileMenu, setMobileMenu] = useState(false);
  const [showLogin, setShowLogin] = useState(false);
  const navigate = useNavigate();
  const { isAuthenticated } = useAuth();
  const { scrollYProgress } = useScroll();

  // MISSION-005 — Today is the front door post-auth (Dashboard remains
  // reachable from the sidebar for the legacy overview).
  const handleLaunchApp = () => {
    if (isAuthenticated) {
      navigate('/today');
    } else {
      setShowLogin(true);
    }
  };

  const handleLoginSuccess = () => {
    setShowLogin(false);
    navigate('/today');
  };
  const headerBg = useTransform(scrollYProgress, [0, 0.05], [0, 1]);

  return (
    <>
    <div className="min-h-screen bg-background overflow-x-hidden">
      {/* Nav */}
      <nav className="fixed top-0 z-50 w-full border-b border-border/50 bg-background/80 backdrop-blur-xl">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6">
          <div className="flex items-center gap-2">
            <span className="text-lg font-bold tracking-tight">{BRAND_NAME}</span>
          </div>
          <div className="hidden items-center gap-8 md:flex">
            <a href="#features" className="text-sm text-muted-foreground transition-colors hover:text-foreground">Features</a>
            <a href="#comparison" className="text-sm text-muted-foreground transition-colors hover:text-foreground">Compare</a>
            <a href="#stats" className="text-sm text-muted-foreground transition-colors hover:text-foreground">Results</a>
            <a href="#testimonials" className="text-sm text-muted-foreground transition-colors hover:text-foreground">Testimonials</a>
            <ThemeToggle />
            <button onClick={handleLaunchApp} className="inline-flex items-center gap-2 rounded-lg gradient-primary px-4 py-2 text-sm font-semibold text-primary-foreground shadow-glow transition-transform hover:scale-105">
              Launch App <ArrowRight className="h-4 w-4" />
            </button>
          </div>
          <button onClick={() => setMobileMenu(!mobileMenu)} className="md:hidden text-muted-foreground">
            {mobileMenu ? <X className="h-6 w-6" /> : <Menu className="h-6 w-6" />}
          </button>
        </div>
        {mobileMenu && (
          <motion.div initial={{ opacity: 0, y: -10 }} animate={{ opacity: 1, y: 0 }} className="border-t border-border bg-card p-4 md:hidden">
            <div className="flex flex-col gap-3">
              <a href="#features" className="text-sm text-muted-foreground" onClick={() => setMobileMenu(false)}>Features</a>
              <a href="#comparison" className="text-sm text-muted-foreground" onClick={() => setMobileMenu(false)}>Compare</a>
              <a href="#stats" className="text-sm text-muted-foreground" onClick={() => setMobileMenu(false)}>Results</a>
              <a href="#testimonials" className="text-sm text-muted-foreground" onClick={() => setMobileMenu(false)}>Testimonials</a>
              <div className="flex items-center gap-2">
                <ThemeToggle />
                <button onClick={handleLaunchApp} className="flex-1 inline-flex items-center justify-center gap-2 rounded-lg gradient-primary px-4 py-2 text-sm font-semibold text-primary-foreground">
                  Launch App <ArrowRight className="h-4 w-4" />
                </button>
              </div>
            </div>
          </motion.div>
        )}
      </nav>

      {/* Hero */}
      <section className="relative overflow-hidden pt-20 pb-20 sm:pt-24 sm:pb-32">
        {/* Animated background mesh */}
        <div className="absolute inset-0 overflow-hidden">
          <motion.div
            animate={{ scale: [1, 1.2, 1], rotate: [0, 5, 0] }}
            transition={{ duration: 20, repeat: Infinity, ease: 'easeInOut' }}
            className="absolute -top-40 -right-40 h-[500px] w-[500px] rounded-full bg-primary/8 blur-3xl"
          />
          <motion.div
            animate={{ scale: [1.2, 1, 1.2], rotate: [0, -5, 0] }}
            transition={{ duration: 25, repeat: Infinity, ease: 'easeInOut' }}
            className="absolute -bottom-40 -left-40 h-[500px] w-[500px] rounded-full bg-[hsl(199,89%,48%)]/8 blur-3xl"
          />
          <motion.div
            animate={{ scale: [1, 1.3, 1] }}
            transition={{ duration: 15, repeat: Infinity, ease: 'easeInOut' }}
            className="absolute top-1/3 left-1/2 h-72 w-72 -translate-x-1/2 rounded-full bg-warning/5 blur-3xl"
          />
          {/* Grid pattern */}
          <div className="absolute inset-0 bg-[linear-gradient(hsl(var(--border)/0.3)_1px,transparent_1px),linear-gradient(90deg,hsl(var(--border)/0.3)_1px,transparent_1px)] bg-[size:60px_60px] [mask-image:radial-gradient(ellipse_80%_50%_at_50%_0%,black_70%,transparent_110%)]" />
        </div>

        <div className="relative mx-auto max-w-7xl px-4 sm:px-6">
          <div className="mx-auto max-w-4xl text-center">
            <motion.div
              initial={{ opacity: 0, y: 30 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.7 }}
            >
              <motion.div
                initial={{ scale: 0.9, opacity: 0 }}
                animate={{ scale: 1, opacity: 1 }}
                transition={{ delay: 0.2 }}
                className="mb-4 inline-flex items-center gap-2 rounded-full border border-primary/20 bg-primary/5 px-4 py-1.5 text-sm text-primary backdrop-blur-sm"
              >
                <Sparkles className="h-3.5 w-3.5" />
                <span>AI-Native Revenue Operating System</span>
                <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-bold">NEW</span>
              </motion.div>

              <h1 className="mb-4 text-4xl font-black tracking-tight sm:text-6xl lg:text-7xl">
                <motion.span
                  initial={{ opacity: 0, y: 20 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.3 }}
                  className="block"
                >
                  Not a StaffMind of records.
                </motion.span>
                <motion.span
                  initial={{ opacity: 0, y: 20 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.5 }}
                  className="block text-gradient"
                >
                  The staffing platform that runs the book.
                </motion.span>
              </h1>
              <motion.p
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                transition={{ delay: 0.7 }}
                className="mx-auto mb-8 max-w-2xl text-lg text-muted-foreground sm:text-xl leading-relaxed"
              >
                An AI-native Revenue Operating System that turns Targets, Pipeline, and Forecast
                into one live cockpit — with AI that reads every deal, reviews the portfolio nightly, and drafts the next move.
                Every AI action is <strong className="text-foreground">governed</strong>: approve, execute, audit, undo.
              </motion.p>
              <motion.div
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 0.9 }}
                className="flex flex-col items-center justify-center gap-4 sm:flex-row"
              >
                <button
                  onClick={handleLaunchApp}
                  className="group inline-flex items-center gap-2 rounded-xl gradient-primary px-8 py-3.5 text-base font-bold text-primary-foreground shadow-glow transition-all hover:scale-105 hover:shadow-lg"
                >
                  Explore Live Demo <ArrowRight className="h-5 w-5 transition-transform group-hover:translate-x-1" />
                </button>
                <a href="#features" className="inline-flex items-center gap-2 rounded-xl border border-border bg-card px-8 py-3.5 text-base font-semibold transition-all hover:bg-accent hover:border-primary/20">
                  See Features <ChevronRight className="h-5 w-5" />
                </a>
              </motion.div>
            </motion.div>
          </div>

          {/* Dashboard preview */}
          <motion.div
            initial={{ opacity: 0, y: 60 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 1, delay: 0.5 }}
            className="relative mx-auto mt-16 max-w-5xl"
          >
            <div className="absolute -inset-4 rounded-3xl bg-gradient-to-b from-primary/20 via-transparent to-transparent blur-2xl" />
            <div className="relative overflow-hidden rounded-2xl border border-border bg-card shadow-2xl">
              <div className="flex items-center gap-2 border-b border-border px-4 py-3 bg-card">
                <div className="h-3 w-3 rounded-full bg-destructive/60" />
                <div className="h-3 w-3 rounded-full bg-warning/60" />
                <div className="h-3 w-3 rounded-full bg-success/60" />
                <span className="ml-2 text-xs text-muted-foreground">{BRAND_NAME} — Mission Control (illustrative preview)</span>
              </div>
              {/* Landing-page preview KPIs. These are illustrative
                  values chosen to match the shape of the demo dataset the
                  visitor will see after signing in (see MANUAL_TEST_GUIDE.md).
                  Kept as constants — the landing page is pre-auth so we
                  can't fetch real KPIs, and empty placeholders ('—') look
                  broken. Trend deltas are directional hints, not claims. */}
              <div className="grid grid-cols-4 gap-4 p-6">
                {[
                  { label: 'Total Pipeline',   value: '$6.9M',  delta: '+18% QoQ',   color: 'text-primary'    },
                  { label: 'Won This Quarter', value: '$2.5M',  delta: '3 deals',    color: 'text-success'    },
                  { label: 'Active Deals',     value: '10',     delta: '4 in Closing', color: 'text-foreground' },
                  { label: 'Win Rate',         value: '75%',    delta: 'FY-to-date', color: 'text-warning'    },
                ].map((item, i) => (
                  <motion.div
                    key={i}
                    initial={{ opacity: 0, y: 10 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: 1 + i * 0.1 }}
                    className="rounded-xl border border-border bg-background p-4 transition-all hover:shadow-glow hover:border-primary/20"
                  >
                    <p className="text-xs text-muted-foreground">{item.label}</p>
                    <p className={`mt-1 text-2xl font-bold ${item.color}`}>{item.value}</p>
                    <p className="mt-1 text-xs text-muted-foreground flex items-center gap-1">
                      <TrendingUp className="h-3 w-3" />{item.delta}
                    </p>
                  </motion.div>
                ))}
              </div>
              <div className="grid grid-cols-3 gap-4 px-6 pb-6">
                <div className="col-span-2 h-48 rounded-xl border border-border bg-background p-4">
                  <p className="text-xs font-medium text-muted-foreground">Pipeline Trend</p>
                  <div className="mt-4 flex h-28 items-end gap-1.5">
                    {[40, 55, 35, 70, 60, 85, 75, 90, 65, 80, 95, 88].map((h, i) => (
                      <motion.div
                        key={i}
                        initial={{ height: 0 }}
                        animate={{ height: `${h}%` }}
                        transition={{ duration: 0.6, delay: 1.2 + i * 0.05 }}
                        className="flex-1 rounded-t gradient-primary opacity-80 hover:opacity-100 transition-opacity"
                      />
                    ))}
                  </div>
                </div>
                <div className="h-48 rounded-xl border border-border bg-background p-4">
                  <p className="text-xs font-medium text-muted-foreground">AI Insights</p>
                  <div className="mt-3 space-y-2">
                    {[
                      { text: 'Acme Analytics ready to close', icon: <Target className="h-3.5 w-3.5" /> },
                      { text: 'Mitsubishi MES needs pricing', icon: <AlertTriangle className="h-3.5 w-3.5" /> },
                      { text: 'Integration line +264% coverage', icon: <Rocket className="h-3.5 w-3.5" /> },
                      { text: 'Artchestra pipeline below plan', icon: <Clock className="h-3.5 w-3.5" /> },
                    ].map((insight, i) => (
                      <motion.div
                        key={i}
                        initial={{ opacity: 0, x: -10 }}
                        animate={{ opacity: 1, x: 0 }}
                        transition={{ delay: 1.5 + i * 0.15 }}
                        className="flex items-center gap-2 rounded-lg bg-primary/5 p-2 text-xs"
                      >
                        <span className="text-primary">{insight.icon}</span>
                        <span className="text-muted-foreground">{insight.text}</span>
                      </motion.div>
                    ))}
                  </div>
                </div>
              </div>
            </div>
            <div className="absolute -bottom-8 -left-8 -right-8 h-40 bg-gradient-to-t from-background to-transparent" />
          </motion.div>
        </div>
      </section>

      {/* Trust Bar */}
      <section className="relative border-y border-border/50 bg-card/30 py-10">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <p className="mb-6 text-center text-xs font-semibold uppercase tracking-widest text-muted-foreground/60">Built for enterprise revenue teams</p>
          <div className="flex flex-wrap items-center justify-center gap-x-10 gap-y-4">
            {industries.map((name, i) => (
              <motion.div
                key={name}
                initial={{ opacity: 0 }}
                whileInView={{ opacity: 1 }}
                viewport={{ once: true }}
                transition={{ delay: i * 0.1 }}
                className="text-sm font-semibold uppercase tracking-wide text-muted-foreground/40 transition-colors hover:text-muted-foreground/70"
              >
                {name}
              </motion.div>
            ))}
          </div>
        </div>
      </section>

      {/* Stats */}
      <section id="stats" className="relative py-20 sm:py-28">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <div className="grid grid-cols-2 gap-8 sm:grid-cols-4">
            {stats.map((stat, i) => (
              <motion.div
                key={stat.label}
                initial={{ opacity: 0, y: 30 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true }}
                transition={{ delay: i * 0.15 }}
                className="group text-center rounded-2xl border border-border/50 bg-card/50 p-6 transition-all hover:border-primary/20 hover:shadow-glow"
              >
                <p className="text-4xl font-black text-gradient sm:text-5xl">
                  <AnimatedCounter value={stat.value} suffix={stat.suffix} />
                </p>
                <p className="mt-2 text-sm font-semibold">{stat.label}</p>
                <p className="mt-1 text-xs text-muted-foreground">{stat.desc}</p>
              </motion.div>
            ))}
          </div>
        </div>
      </section>

      {/* Features */}
      <section id="features" className="relative py-20 sm:py-28">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <div className="mx-auto mb-16 max-w-2xl text-center">
            <motion.div
              initial={{ opacity: 0, y: 20 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true }}
            >
              <span className="mb-4 inline-block rounded-full bg-primary/10 px-3 py-1 text-xs font-semibold text-primary">PLATFORM CAPABILITIES</span>
              <h2 className="mb-4 text-3xl font-bold tracking-tight sm:text-4xl">
                An AI Organization that <span className="text-gradient">Runs Your Revenue</span>
              </h2>
              <p className="text-muted-foreground">
                Agentic where it's safe, human-governed where it matters — every capability grounded in your own data, every AI action auditable.
              </p>
            </motion.div>
          </div>
          <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
            {features.map((feature, i) => (
              <motion.div
                key={feature.title}
                initial={{ opacity: 0, y: 20 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true }}
                transition={{ delay: i * 0.1 }}
                className="group relative rounded-2xl border border-border bg-card p-6 shadow-card transition-all hover:border-primary/30 hover:shadow-glow overflow-hidden"
              >
                {/* Hover gradient */}
                <div className={`absolute inset-0 bg-gradient-to-br ${feature.gradient} opacity-0 group-hover:opacity-[0.03] transition-opacity duration-500`} />
                <div className={`relative mb-4 inline-flex items-center justify-center rounded-xl bg-gradient-to-br ${feature.gradient} p-3 text-white shadow-lg`}>
                  <feature.icon className="h-6 w-6" />
                </div>
                <h3 className="relative mb-2 text-lg font-semibold">{feature.title}</h3>
                <p className="relative text-sm text-muted-foreground leading-relaxed">{feature.desc}</p>
                <div className="relative mt-4 flex items-center gap-1 text-xs font-medium text-primary opacity-0 group-hover:opacity-100 transition-opacity">
                  Learn more <ArrowUpRight className="h-3 w-3" />
                </div>
              </motion.div>
            ))}
          </div>
        </div>
      </section>

      {/* Capabilities / Lifecycle */}
      <section className="relative py-20 sm:py-28 bg-card/50">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <div className="grid gap-16 lg:grid-cols-2 lg:items-center">
            <div>
              <span className="mb-4 inline-block rounded-full bg-success/10 px-3 py-1 text-xs font-semibold text-success">FULL LIFECYCLE</span>
              <h2 className="mb-6 text-3xl font-bold tracking-tight sm:text-4xl">
                Built for the <span className="text-gradient">Complete Lifecycle</span>
              </h2>
              <p className="mb-8 text-muted-foreground leading-relaxed">
                From first meeting to active customer — every stage is composed into one workspace, read by AI, and governed by humans.
              </p>
              <div className="space-y-3">
                {[
                  'Lead capture with AI enrichment (held for approval)',
                  'Stage-gated opportunity progression with governance',
                  'Deal Coach reads each deal for risk, event-driven',
                  'Proposals and quotes with a full negotiation history',
                  'Contract request and executed handoff to CLM',
                  'Auto-close and account activation on contract signature',
                  'Opportunity & Customer Workspaces with explained health',
                  'Renewal and expansion intelligence post-Won',
                ].map((item, i) => (
                  <motion.div
                    key={i}
                    initial={{ opacity: 0, x: -20 }}
                    whileInView={{ opacity: 1, x: 0 }}
                    viewport={{ once: true }}
                    transition={{ delay: i * 0.05 }}
                    className="flex items-start gap-3 rounded-lg p-2 transition-colors hover:bg-background"
                  >
                    <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-success" />
                    <span className="text-sm">{item}</span>
                  </motion.div>
                ))}
              </div>
            </div>
            <div className="relative">
              <div className="absolute -inset-4 rounded-3xl bg-gradient-to-br from-primary/10 to-transparent blur-2xl" />
              <div className="relative rounded-2xl border border-border bg-card p-6 shadow-card">
                <h3 className="mb-4 text-sm font-semibold text-muted-foreground tracking-wider">OPPORTUNITY LIFECYCLE</h3>
                <div className="space-y-3">
                  {[
                    { stage: 'Lead Created', status: 'Complete', time: '2 days ago', ai: 'AI enriched company data' },
                    { stage: 'Qualification', status: 'Complete', time: '1 day ago', ai: 'BANT criteria validated' },
                    { stage: 'Development', status: 'In Progress', time: 'Today', ai: 'Stakeholder map built' },
                    { stage: 'Proposal', status: 'Upcoming', time: 'Est. 5 days', ai: 'AI drafting proposal' },
                    { stage: 'Negotiation', status: 'Upcoming', time: 'Est. 12 days', ai: null },
                    { stage: 'Close', status: 'Upcoming', time: 'Est. 18 days', ai: null },
                  ].map((item, i) => (
                    <motion.div
                      key={i}
                      initial={{ opacity: 0, x: 20 }}
                      whileInView={{ opacity: 1, x: 0 }}
                      viewport={{ once: true }}
                      transition={{ delay: i * 0.1 }}
                      className="flex items-center gap-4 rounded-lg border border-border p-3 transition-all hover:border-primary/20 hover:bg-background"
                    >
                      <div className={`h-3 w-3 rounded-full shrink-0 ${
                        item.status === 'Complete' ? 'bg-success' :
                        item.status === 'In Progress' ? 'bg-primary animate-pulse' :
                        'bg-muted-foreground/30'
                      }`} />
                      <div className="flex-1 min-w-0">
                        <p className="text-sm font-medium">{item.stage}</p>
                        <div className="flex items-center gap-2">
                          <p className="text-xs text-muted-foreground">{item.status}</p>
                          {item.ai && (
                            <span className="inline-flex items-center gap-1 rounded-full bg-primary/5 px-2 py-0.5 text-xs text-primary">
                              <Sparkles className="h-2.5 w-2.5" /> {item.ai}
                            </span>
                          )}
                        </div>
                      </div>
                      <span className="text-xs text-muted-foreground shrink-0">{item.time}</span>
                    </motion.div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Comparison Table */}
      <section id="comparison" className="relative py-20 sm:py-28">
        <div className="mx-auto max-w-4xl px-4 sm:px-6">
          <div className="mb-16 text-center">
            <span className="mb-4 inline-block rounded-full bg-warning/10 px-3 py-1 text-xs font-semibold text-warning">WHY {BRAND_NAME.toUpperCase()}</span>
            <h2 className="mb-4 text-3xl font-bold tracking-tight sm:text-4xl">
              Legacy StaffMind vs <span className="text-gradient">an AI-native StaffMind</span>
            </h2>
            <p className="text-muted-foreground">See why teams are moving beyond the StaffMind of records</p>
          </div>
          <motion.div
            initial={{ opacity: 0, y: 20 }}
            whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true }}
            className="overflow-hidden rounded-2xl border border-border bg-card shadow-card"
          >
            <div className="grid grid-cols-3 border-b border-border bg-muted/30 p-4 text-sm font-semibold">
              <span>Capability</span>
              <span className="text-center text-gradient">{BRAND_NAME}</span>
              <span className="text-center text-muted-foreground">Legacy StaffMind</span>
            </div>
            {comparisonRows.map((row, i) => (
              <motion.div
                key={row.feature}
                initial={{ opacity: 0 }}
                whileInView={{ opacity: 1 }}
                viewport={{ once: true }}
                transition={{ delay: i * 0.05 }}
                className="grid grid-cols-3 items-center border-b border-border/50 p-4 text-sm transition-colors hover:bg-muted/20"
              >
                <span className="font-medium">{row.feature}</span>
                <span className="flex justify-center">
                  {row.pinacca === true ? <Check className="h-5 w-5 text-success" /> :
                   <span className="text-xs font-semibold text-success">{row.pinacca}</span>}
                </span>
                <span className="flex justify-center">
                  {row.legacy === true ? <Check className="h-5 w-5 text-muted-foreground/50" /> :
                   row.legacy === false ? <Minus className="h-5 w-5 text-muted-foreground/30" /> :
                   row.legacy === 'partial' ? <span className="text-xs text-muted-foreground">Partial</span> :
                   <span className="text-xs text-muted-foreground">{row.legacy}</span>}
                </span>
              </motion.div>
            ))}
          </motion.div>
        </div>
      </section>

      {/* Testimonials */}
      <section id="testimonials" className="relative py-20 sm:py-28 bg-card/50">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <div className="mb-16 text-center">
            <span className="mb-4 inline-block rounded-full bg-primary/10 px-3 py-1 text-xs font-semibold text-primary">BUILT FOR THESE ROLES</span>
            <h2 className="text-3xl font-bold tracking-tight sm:text-4xl">
              What the <span className="text-gradient">StaffMind</span> Does for Each Seat
            </h2>
            <p className="mt-4 text-muted-foreground max-w-2xl mx-auto">
              One brain, every surface — how the platform shows up for the people who run revenue.
            </p>
          </div>
          <div className="grid gap-6 sm:grid-cols-3">
            {[
              { quote: "Ask StaffMind answers questions straight from my own pipeline with cited evidence, and drafts the follow-up — I just approve it. Nothing sends without me.", name: "Account Executive", title: "The seller's front door: Today", icon: Users },
              { quote: "The Deal Coach reads every deal for risk and only pings me when something new actually matters. Explained health means I trust the score — it's the sum of its evidence.", name: "Sales Manager", title: "The team view: Mission Control", icon: Target },
              { quote: "One revenue briefing — attainment, gap, coverage, concentration — computed once, plus what-if scenarios. And a nightly AI cycle that escalates only what needs judgment.", name: "Chief Revenue Officer", title: "The leadership surface", icon: LineChart },
            ].map((t, i) => (
              <motion.div
                key={i}
                initial={{ opacity: 0, y: 20 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true }}
                transition={{ delay: i * 0.15 }}
                className="group rounded-2xl border border-border bg-card p-6 shadow-card transition-all hover:border-primary/20 hover:shadow-glow"
              >
                <p className="mb-6 text-sm text-muted-foreground leading-relaxed">{t.quote}</p>
                <div className="flex items-center gap-3">
                  <div className="flex h-10 w-10 items-center justify-center rounded-full gradient-primary text-primary-foreground">
                    <t.icon className="h-5 w-5" />
                  </div>
                  <div>
                    <p className="text-sm font-semibold">{t.name}</p>
                    <p className="text-xs text-muted-foreground">{t.title}</p>
                  </div>
                </div>
              </motion.div>
            ))}
          </div>
        </div>
      </section>

      {/* CTA */}
      <section className="relative py-20 sm:py-28">
        <div className="mx-auto max-w-4xl px-4 text-center sm:px-6">
          <motion.div
            initial={{ opacity: 0, scale: 0.95 }}
            whileInView={{ opacity: 1, scale: 1 }}
            viewport={{ once: true }}
            className="relative overflow-hidden rounded-3xl gradient-primary p-12 shadow-glow sm:p-16"
          >
            {/* Decorative circles */}
            <div className="absolute -top-20 -right-20 h-40 w-40 rounded-full bg-white/10 blur-2xl" />
            <div className="absolute -bottom-20 -left-20 h-40 w-40 rounded-full bg-white/10 blur-2xl" />
            <div className="relative">
              <h2 className="mb-4 text-3xl font-bold text-primary-foreground sm:text-4xl">
                Ready to Run Your Revenue?
              </h2>
              <p className="mb-8 text-primary-foreground/80 max-w-lg mx-auto">
                Move beyond the StaffMind of records. Put an AI organization to work on your book — governed, audited, and grounded in your own data.
              </p>
              <div className="flex flex-col items-center justify-center gap-4 sm:flex-row">
                <button
                  onClick={handleLaunchApp}
                  className="group inline-flex items-center gap-2 rounded-xl bg-card px-8 py-3.5 text-base font-bold text-card-foreground transition-all hover:scale-105 shadow-lg"
                >
                  Explore Live Demo <ArrowRight className="h-5 w-5 transition-transform group-hover:translate-x-1" />
                </button>
                <a href="#features" className="inline-flex items-center gap-2 text-sm font-medium text-primary-foreground/80 hover:text-primary-foreground transition-colors">
                  <Play className="h-4 w-4" /> Watch Demo
                </a>
              </div>
            </div>
          </motion.div>
        </div>
      </section>

      {/* Footer */}
      <footer className="border-t border-border py-16">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          <div className="grid gap-8 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <div className="flex items-center gap-2 mb-4">
                <span className="text-lg font-bold tracking-tight">{BRAND_NAME}</span>
              </div>
              <p className="text-sm text-muted-foreground leading-relaxed">The AI-native Revenue Operating System — agentic where it's safe, human-governed where it matters.</p>
            </div>
            <div>
              <h4 className="mb-4 text-sm font-semibold">Explore</h4>
              <div className="space-y-2">
                {[
                  { label: 'Features', href: '#features' },
                  { label: 'Compare', href: '#comparison' },
                  { label: 'Results', href: '#stats' },
                  { label: 'Testimonials', href: '#testimonials' },
                ].map(item => (
                  <a key={item.label} href={item.href} className="block text-sm text-muted-foreground hover:text-foreground transition-colors">{item.label}</a>
                ))}
              </div>
            </div>
            <div>
              <h4 className="mb-4 text-sm font-semibold">Get started</h4>
              <div className="space-y-2">
                <button onClick={handleLaunchApp} className="block text-left text-sm text-muted-foreground hover:text-foreground transition-colors">Launch App</button>
              </div>
            </div>
          </div>
          <div className="mt-12 flex items-center justify-center border-t border-border pt-8">
            <p className="text-xs text-muted-foreground">© 2026 Pinacca Inc. All rights reserved.</p>
          </div>
        </div>
      </footer>
    </div>

    <LoginModal open={showLogin} onClose={() => setShowLogin(false)} onSuccess={handleLoginSuccess} />
    </>
  );
};

export default Landing;
