import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  ArrowRight,
  Check,
  Clock,
  Eye,
  GitBranch,
  History,
  Menu,
  MessageSquare,
  Moon,
  Network,
  ShieldAlert,
  Sun,
  Upload,
  UserCheck,
  X,
} from 'lucide-react';
import { ThemeMode, applyTheme, getInitialTheme } from '../theme';
import './landing.css';

interface LandingPageProps {
  onOpenApp: () => void;
  onReturnHome: () => void;
}

interface HeroNodeDetail {
  id: string;
  label: string;
  role: string;
  stateLabel: string;
  attribute: string;
  value: string;
  validWindow: string;
  source: string;
  note: string;
}

const HERO_NODES: HeroNodeDetail[] = [
  {
    id: 'server-a',
    label: 'Server A',
    role: 'Primary Compute Node',
    stateLabel: 'Current',
    attribute: 'python_version',
    value: 'Python 3.12',
    validWindow: '2026-06-10 → Present',
    source: 'Deploy Log (90%)',
    note: 'Replaced Python 3.10 cleanly while keeping the earlier record in timeline history.',
  },
  {
    id: 'python-310',
    label: 'Python 3.10',
    role: 'Superseded Baseline',
    stateLabel: 'Historical',
    attribute: 'python_version',
    value: '3.10',
    validWindow: '2026-01-10 → 2026-06-10',
    source: 'Configuration File (100%)',
    note: 'Preserved automatically when Server A migrated to 3.12; still queryable by date.',
  },
  {
    id: 'app-b',
    label: 'App B',
    role: 'Downstream Service',
    stateLabel: 'Dependent',
    attribute: 'depends_on',
    value: 'Server A',
    validWindow: '2026-01-15 → Present',
    source: 'Architecture Document (80%)',
    note: 'Receives compatibility warnings whenever an upstream dependency on Server A changes.',
  },
  {
    id: 'staging',
    label: 'Staging Scope',
    role: 'Scoped Runtime',
    stateLabel: 'Coexisting',
    attribute: 'python_version',
    value: 'Python 3.10',
    validWindow: '2026-07-01 → Present',
    source: 'Engineer Note (60%)',
    note: 'Coexists simultaneously alongside production without overwriting active global truth.',
  },
];

const FEATURE_CARDS = [
  {
    key: 'A',
    title: 'Intelligent Memory Ingestion',
    description:
      'Ingest natural sentences, deployment log lines, JSON configurations, or CSV rows and normalize them into structured entity-attribute memories.',
    icon: Upload,
    span: 'lg:col-span-6',
    detail: 'Supports Natural Text, Deployment Logs, JSON, and CSV',
  },
  {
    key: 'B',
    title: 'Entity Timeline',
    description:
      'Follow how any property evolves over time. Superseded facts are closed with validity dates instead of deleted, enabling point-in-time queries.',
    icon: History,
    span: 'lg:col-span-6',
    detail: 'Full chronological trail with As-Of date lookup',
  },
  {
    key: 'C',
    title: 'Ask Memory',
    description:
      'Query current state, historical snapshots, and affected downstream systems in plain English with provenance-backed answers.',
    icon: MessageSquare,
    span: 'lg:col-span-4',
    detail: 'Scope-aware & plan-aware natural-language retrieval',
  },
  {
    key: 'D',
    title: 'Memory Graph',
    description:
      'Visualize entities, aliases, and service dependencies as an interactive relationship network to trace downstream impact before making changes.',
    icon: Network,
    span: 'lg:col-span-4',
    detail: 'Interactive entity & dependency impact mapping',
  },
  {
    key: 'E',
    title: 'Conflict Detection',
    description:
      'Automatically compare incoming claims against existing knowledge and decide whether to Replace, Modify, Coexist, or Reject via deterministic rules.',
    icon: ShieldAlert,
    span: 'lg:col-span-4',
    detail: 'Source trust, timestamp & scope conflict engine',
  },
  {
    key: 'F',
    title: 'Decision Transparency',
    description:
      'Inspect clear human explanations and exact rule audit logs explaining why every piece of information was accepted, updated, or rejected.',
    icon: Eye,
    span: 'lg:col-span-4',
    detail: 'Complete decision log with CSV audit export',
  },
  {
    key: 'G',
    title: 'Human Override',
    description:
      'Allow authorized operators to assert or correct memories manually with mandatory attribution, reason tracking, and safe reversible undo.',
    icon: UserCheck,
    span: 'lg:col-span-4',
    detail: 'Auditable manual_override workflow with undo safeguard',
  },
  {
    key: 'H',
    title: 'Evaluation Suite',
    description:
      'Verify conflict accuracy, historical preservation, and live stored records across read-only and isolated evaluation runs.',
    icon: Activity,
    span: 'lg:col-span-4',
    detail: 'My Data & Standard Regression benchmarks',
  },
] as const;

const WORKFLOW_STEPS = [
  {
    step: '01',
    title: 'Ingest',
    description:
      'Provide updates to MemoryMesh as plain statements, deployment log entries, JSON configurations, or CSV rows alongside their source and timestamp.',
  },
  {
    step: '02',
    title: 'Organize',
    description:
      'MemoryMesh extracts structured facts, links entities and dependencies, and evaluates changes deterministically—replacing, refining, coexisting, or rejecting.',
  },
  {
    step: '03',
    title: 'Retrieve',
    description:
      'Ask questions in natural language, inspect chronological entity timelines, review conflict decisions, and apply manual overrides whenever needed.',
  },
] as const;

const DIFFERENTIATORS = [
  {
    title: 'Structured memory management',
    body: 'Facts are organized by entity, attribute, value, and environment scope instead of remaining buried in unstructured text chunks.',
  },
  {
    title: 'Historical information preservation',
    body: 'Nothing is silently overwritten or erased. Older truths move cleanly into history with exact valid-from and valid-to windows.',
  },
  {
    title: 'Deterministic conflict resolution',
    body: 'While AI assists with text extraction, update, coexistence, and rejection decisions always come from repeatable, inspectable rules.',
  },
  {
    title: 'Source provenance',
    body: 'Every stored memory records where it came from, its source reliability score, and corroborating confirmations over time.',
  },
  {
    title: 'Dependency-aware impact analysis',
    body: 'See which applications or downstream services depend on an entity before an upstream runtime or configuration change ripples through.',
  },
  {
    title: 'Human-controlled memory overrides',
    body: 'Authorized team members can step in when automated ingestion rejects or doubts a claim, with mandatory reason logging and reversible undo.',
  },
  {
    title: 'Transparent decision auditing',
    body: 'Every outcome is accompanied by plain-language reasoning and a downloadable decision audit log for technical and operational review.',
  },
] as const;

function useRevealObserver() {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const root = ref.current;
    if (!root || typeof IntersectionObserver === 'undefined') return;
    const targets = Array.from(root.querySelectorAll<HTMLElement>('.mm-reveal'));
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.setAttribute('data-visible', 'true');
            observer.unobserve(entry.target);
          }
        }
      },
      { threshold: 0.08, rootMargin: '0px 0px -30px 0px' },
    );
    for (const el of targets) observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return ref;
}

export function LandingPage({ onOpenApp, onReturnHome }: LandingPageProps) {
  const [theme, setTheme] = useState<ThemeMode>(getInitialTheme);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [activeNodeId, setActiveNodeId] = useState<string>('server-a');
  const containerRef = useRevealObserver();

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  const activeNode =
    HERO_NODES.find((node) => node.id === activeNodeId) || HERO_NODES[0];

  function scrollToSection(sectionId: string) {
    setMobileMenuOpen(false);
    const el = document.getElementById(sectionId);
    if (!el) return;
    const prefersReduced = window.matchMedia?.(
      '(prefers-reduced-motion: reduce)',
    ).matches;
    el.scrollIntoView({
      behavior: prefersReduced ? 'auto' : 'smooth',
      block: 'start',
    });
  }

  function handleLogoClick() {
    setMobileMenuOpen(false);
    onReturnHome();
    const prefersReduced = window.matchMedia?.(
      '(prefers-reduced-motion: reduce)',
    ).matches;
    window.scrollTo({
      top: 0,
      behavior: prefersReduced ? 'auto' : 'smooth',
    });
  }

  return (
    <div
      ref={containerRef}
      className="min-h-screen bg-slate-50 text-slate-900 dark:bg-[#070b14] dark:text-slate-100 transition-colors duration-200 selection:bg-blue-600 selection:text-white"
    >
      {/* Subtle Ambient Background Gradient */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-x-0 top-0 h-[520px] overflow-hidden -z-0"
      >
        <div className="mx-auto max-w-6xl h-full relative">
          <div className="absolute -top-36 left-1/4 w-[460px] h-[340px] rounded-full bg-blue-500/10 dark:bg-blue-600/15 blur-3xl" />
          <div className="absolute -top-24 right-1/6 w-[380px] h-[300px] rounded-full bg-violet-500/10 dark:bg-violet-600/15 blur-3xl" />
        </div>
      </div>

      {/* Sticky Navigation Bar (3-Zone Top Bar Contract) */}
      <header className="sticky top-0 z-40 border-b border-slate-200/80 dark:border-slate-800/80 bg-white/85 dark:bg-[#070b14]/85 backdrop-blur-md">
        <div className="max-w-6xl mx-auto h-16 px-4 sm:px-6 flex items-center justify-between gap-8">
          {/* Zone 1: Existing MemoryMesh Brand Mark */}
          <button
            type="button"
            onClick={handleLogoClick}
            className="inline-flex items-center gap-2.5 whitespace-nowrap shrink-0 text-left rounded-md py-1"
            aria-label="MemoryMesh home"
          >
            <span className="w-7 h-7 rounded-md bg-blue-600 text-white flex items-center justify-center font-bold text-xs shrink-0">
              M
            </span>
            <span className="text-[15px] font-bold tracking-tight text-slate-900 dark:text-slate-100">
              MemoryMesh
            </span>
          </button>

          {/* Zone 2: Clean Single-Line Navigation Links */}
          <nav
            aria-label="Primary navigation"
            className="hidden md:flex items-center gap-7 text-sm font-medium text-slate-600 dark:text-slate-300"
          >
            <a
              href="#features"
              onClick={(e) => {
                e.preventDefault();
                scrollToSection('features');
              }}
              className="hover:text-slate-900 dark:hover:text-white hover:underline underline-offset-4 whitespace-nowrap shrink-0 transition-colors"
            >
              Features
            </a>
            <a
              href="#how-it-works"
              onClick={(e) => {
                e.preventDefault();
                scrollToSection('how-it-works');
              }}
              className="hover:text-slate-900 dark:hover:text-white hover:underline underline-offset-4 whitespace-nowrap shrink-0 transition-colors"
            >
              How It Works
            </a>
            <a
              href="#why-memorymesh"
              onClick={(e) => {
                e.preventDefault();
                scrollToSection('why-memorymesh');
              }}
              className="hover:text-slate-900 dark:hover:text-white hover:underline underline-offset-4 whitespace-nowrap shrink-0 transition-colors"
            >
              Why MemoryMesh
            </a>
          </nav>

          {/* Zone 3: Theme Switcher + Primary Get Started Action */}
          <div className="flex items-center gap-2.5 shrink-0">
            <button
              type="button"
              onClick={() =>
                setTheme((prev) => (prev === 'light' ? 'dark' : 'light'))
              }
              aria-label={
                theme === 'light'
                  ? 'Switch to dark mode'
                  : 'Switch to light mode'
              }
              title={
                theme === 'light'
                  ? 'Switch to dark mode'
                  : 'Switch to light mode'
              }
              className="inline-flex items-center justify-center w-10 h-10 rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors shrink-0"
            >
              {theme === 'light' ? (
                <Moon className="w-4 h-4" strokeWidth={1.75} />
              ) : (
                <Sun className="w-4 h-4" strokeWidth={1.75} />
              )}
            </button>

            <button
              type="button"
              onClick={onOpenApp}
              className="hidden sm:inline-flex items-center gap-1.5 px-4 py-2.5 text-xs sm:text-sm font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 whitespace-nowrap shrink-0 transition-all duration-150"
            >
              <span>Get Started</span>
              <ArrowRight className="w-3.5 h-3.5" strokeWidth={2} />
            </button>

            <button
              type="button"
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-expanded={mobileMenuOpen}
              aria-label={
                mobileMenuOpen ? 'Close navigation menu' : 'Open navigation menu'
              }
              className="md:hidden inline-flex items-center justify-center w-10 h-10 rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors"
            >
              {mobileMenuOpen ? (
                <X className="w-4 h-4" strokeWidth={1.75} />
              ) : (
                <Menu className="w-4 h-4" strokeWidth={1.75} />
              )}
            </button>
          </div>
        </div>

        {/* Mobile Slide-Down Menu */}
        {mobileMenuOpen && (
          <div className="md:hidden border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-[#090e1a] px-4 py-4 space-y-2">
            {[
              { id: 'features', label: 'Features' },
              { id: 'how-it-works', label: 'How It Works' },
              { id: 'why-memorymesh', label: 'Why MemoryMesh' },
            ].map((item) => (
              <a
                key={item.id}
                href={`#${item.id}`}
                onClick={(e) => {
                  e.preventDefault();
                  scrollToSection(item.id);
                }}
                className="block px-3 py-2.5 rounded-lg text-sm font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800/70"
              >
                {item.label}
              </a>
            ))}
            <button
              type="button"
              onClick={onOpenApp}
              className="w-full mt-2 inline-flex items-center justify-center gap-2 px-4 py-2.5 text-sm font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 transition-colors"
            >
              <span>Get Started</span>
              <ArrowRight className="w-4 h-4" strokeWidth={2} />
            </button>
          </div>
        )}
      </header>

      <main className="relative z-10">
        {/* HERO SECTION */}
        <section className="max-w-6xl mx-auto px-4 sm:px-6 pt-14 pb-16 sm:pt-20 sm:pb-24">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-12 items-center">
            <div className="lg:col-span-6 space-y-6">
              <p className="mm-fade-up text-xs sm:text-[13px] font-medium text-blue-600 dark:text-blue-400 tracking-normal">
                Conflict-Aware AI Memory Infrastructure
              </p>

              <h1
                className="mm-fade-up-delay-1 font-bold tracking-tight text-slate-900 dark:text-white leading-[1.08]"
                style={{
                  fontSize: 'clamp(2.25rem, 4vw, 3.6rem)',
                  textWrap: 'balance',
                }}
              >
                Your AI Memory. Connected. Organized. Under Your Control.
              </h1>

              <p className="mm-fade-up-delay-2 text-base sm:text-[17px] text-slate-600 dark:text-slate-300 leading-relaxed max-w-xl">
                MemoryMesh is an intelligent, structured memory management
                system designed to organize, preserve, and retrieve information
                across AI workflows. Keep your knowledge connected, maintain its
                history, and stay in control of how information evolves.
              </p>

              <div className="mm-fade-up-delay-2 flex flex-wrap items-center gap-3 pt-1">
                <button
                  type="button"
                  onClick={onOpenApp}
                  className="inline-flex items-center justify-center gap-2 px-6 py-3 text-sm font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 hover:-translate-y-0.5 whitespace-nowrap shrink-0 transition-all duration-150"
                >
                  <span>Get Started</span>
                  <ArrowRight className="w-4 h-4" strokeWidth={2} />
                </button>

                <button
                  type="button"
                  onClick={() => scrollToSection('features')}
                  className="inline-flex items-center justify-center gap-2 px-6 py-3 text-sm font-semibold text-slate-800 dark:text-slate-100 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap shrink-0 transition-colors duration-150"
                >
                  <span>Explore Features</span>
                </button>
              </div>

              <div className="pt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
                <span>Temporal Validity</span>
                <span aria-hidden="true">·</span>
                <span>Source Provenance</span>
                <span aria-hidden="true">·</span>
                <span>Deterministic Rules</span>
                <span aria-hidden="true">·</span>
                <span>Auditable Human Overrides</span>
              </div>
            </div>

            {/* Interactive Connected Memory Graph Visual */}
            <div className="lg:col-span-6">
              <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0c1220] p-5 sm:p-6 space-y-4">
                <div className="flex items-center justify-between gap-4 border-b border-slate-100 dark:border-slate-800/80 pb-3.5">
                  <div>
                    <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                      Connected Memory Graph
                    </div>
                    <div className="text-xs text-slate-500 dark:text-slate-400">
                      Select any node to inspect state, provenance, and timeline
                    </div>
                  </div>
                  <span className="font-mono text-[11px] text-blue-600 dark:text-blue-400 whitespace-nowrap">
                    3.10 → 3.12
                  </span>
                </div>

                {/* SVG Interactive Node Relationship Map */}
                <div className="rounded-xl border border-slate-100 dark:border-slate-800/90 bg-slate-50/80 dark:bg-[#070b14] p-3">
                  <svg
                    viewBox="0 0 540 270"
                    className="w-full h-auto"
                    role="img"
                    aria-label="Interactive graph showing Server A connected to Python 3.12, Python 3.10 historical record, App B dependency, and Staging Scope"
                  >
                    <defs>
                      <linearGradient
                        id="mmEdgeBlue"
                        x1="0%"
                        y1="0%"
                        x2="100%"
                        y2="0%"
                      >
                        <stop offset="0%" stopColor="#3b82f6" />
                        <stop offset="100%" stopColor="#8b5cf6" />
                      </linearGradient>
                    </defs>

                    {/* Edges */}
                    <path
                      d="M 270 120 C 200 120, 175 64, 125 64"
                      fill="none"
                      stroke="url(#mmEdgeBlue)"
                      strokeWidth="2"
                      className="mm-edge-flow"
                    />
                    <path
                      d="M 270 120 C 200 120, 175 204, 125 204"
                      fill="none"
                      stroke="#64748b"
                      strokeWidth="1.5"
                      strokeDasharray="4 4"
                      opacity="0.7"
                    />
                    <path
                      d="M 270 120 C 340 120, 365 64, 415 64"
                      fill="none"
                      stroke="#8b5cf6"
                      strokeWidth="2"
                      className="mm-edge-flow"
                    />
                    <path
                      d="M 270 120 C 340 120, 365 204, 415 204"
                      fill="none"
                      stroke="#0ea5e9"
                      strokeWidth="1.75"
                      className="mm-edge-flow"
                    />

                    {/* Edge Labels */}
                    <text
                      x="184"
                      y="78"
                      textAnchor="middle"
                      className="fill-slate-500 dark:fill-slate-400 text-[10px] font-mono"
                    >
                      supersedes
                    </text>
                    <text
                      x="184"
                      y="196"
                      textAnchor="middle"
                      className="fill-slate-500 dark:fill-slate-400 text-[10px] font-mono"
                    >
                      history
                    </text>
                    <text
                      x="356"
                      y="78"
                      textAnchor="middle"
                      className="fill-slate-500 dark:fill-slate-400 text-[10px] font-mono"
                    >
                      depends_on
                    </text>
                    <text
                      x="356"
                      y="196"
                      textAnchor="middle"
                      className="fill-slate-500 dark:fill-slate-400 text-[10px] font-mono"
                    >
                      coexists
                    </text>

                    {/* Center Node: Server A */}
                    <g
                      role="button"
                      tabIndex={0}
                      onClick={() => setActiveNodeId('server-a')}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setActiveNodeId('server-a');
                        }
                      }}
                      className="cursor-pointer"
                      aria-label="Inspect Server A node"
                    >
                      <rect
                        x="200"
                        y="92"
                        width="140"
                        height="56"
                        rx="12"
                        fill={theme === 'dark' ? '#111c33' : '#ffffff'}
                        stroke={
                          activeNodeId === 'server-a' ? '#3b82f6' : '#334155'
                        }
                        strokeWidth={activeNodeId === 'server-a' ? '2.2' : '1.2'}
                      />
                      <text
                        x="270"
                        y="116"
                        textAnchor="middle"
                        className="fill-slate-900 dark:fill-slate-100 text-[13px] font-semibold"
                      >
                        Server A
                      </text>
                      <text
                        x="270"
                        y="134"
                        textAnchor="middle"
                        className="fill-blue-600 dark:fill-blue-400 text-[11px] font-mono"
                      >
                        Python 3.12 · Current
                      </text>
                    </g>

                    {/* Top Left Node: Python 3.10 Historical */}
                    <g
                      role="button"
                      tabIndex={0}
                      onClick={() => setActiveNodeId('python-310')}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setActiveNodeId('python-310');
                        }
                      }}
                      className="cursor-pointer"
                      aria-label="Inspect Python 3.10 historical node"
                    >
                      <rect
                        x="18"
                        y="36"
                        width="132"
                        height="54"
                        rx="10"
                        fill={theme === 'dark' ? '#0f172a' : '#ffffff'}
                        stroke={
                          activeNodeId === 'python-310' ? '#3b82f6' : '#475569'
                        }
                        strokeWidth={
                          activeNodeId === 'python-310' ? '2.2' : '1.1'
                        }
                      />
                      <text
                        x="84"
                        y="59"
                        textAnchor="middle"
                        className="fill-slate-900 dark:fill-slate-100 text-[12px] font-semibold"
                      >
                        Python 3.10
                      </text>
                      <text
                        x="84"
                        y="76"
                        textAnchor="middle"
                        className="fill-slate-500 dark:fill-slate-400 text-[10px] font-mono"
                      >
                        Historical · Preserved
                      </text>
                    </g>

                    {/* Bottom Left Node: Audit Provenance */}
                    <g
                      role="button"
                      tabIndex={0}
                      onClick={() => setActiveNodeId('python-310')}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setActiveNodeId('python-310');
                        }
                      }}
                      className="cursor-pointer"
                      aria-label="Inspect Timeline Window node"
                    >
                      <rect
                        x="18"
                        y="176"
                        width="132"
                        height="54"
                        rx="10"
                        fill={theme === 'dark' ? '#0f172a' : '#ffffff'}
                        stroke="#475569"
                        strokeWidth="1.1"
                      />
                      <text
                        x="84"
                        y="199"
                        textAnchor="middle"
                        className="fill-slate-900 dark:fill-slate-100 text-[12px] font-semibold"
                      >
                        Jan → Jun 2026
                      </text>
                      <text
                        x="84"
                        y="216"
                        textAnchor="middle"
                        className="fill-slate-500 dark:fill-slate-400 text-[10px] font-mono"
                      >
                        valid_to closed
                      </text>
                    </g>

                    {/* Top Right Node: App B */}
                    <g
                      role="button"
                      tabIndex={0}
                      onClick={() => setActiveNodeId('app-b')}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setActiveNodeId('app-b');
                        }
                      }}
                      className="cursor-pointer"
                      aria-label="Inspect App B dependent node"
                    >
                      <rect
                        x="390"
                        y="36"
                        width="132"
                        height="54"
                        rx="10"
                        fill={theme === 'dark' ? '#0f172a' : '#ffffff'}
                        stroke={
                          activeNodeId === 'app-b' ? '#8b5cf6' : '#475569'
                        }
                        strokeWidth={activeNodeId === 'app-b' ? '2.2' : '1.1'}
                      />
                      <text
                        x="456"
                        y="59"
                        textAnchor="middle"
                        className="fill-slate-900 dark:fill-slate-100 text-[12px] font-semibold"
                      >
                        App B
                      </text>
                      <text
                        x="456"
                        y="76"
                        textAnchor="middle"
                        className="fill-violet-600 dark:fill-violet-400 text-[10px] font-mono"
                      >
                        Downstream Impact
                      </text>
                    </g>

                    {/* Bottom Right Node: Staging */}
                    <g
                      role="button"
                      tabIndex={0}
                      onClick={() => setActiveNodeId('staging')}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setActiveNodeId('staging');
                        }
                      }}
                      className="cursor-pointer"
                      aria-label="Inspect Staging Scope node"
                    >
                      <rect
                        x="390"
                        y="176"
                        width="132"
                        height="54"
                        rx="10"
                        fill={theme === 'dark' ? '#0f172a' : '#ffffff'}
                        stroke={
                          activeNodeId === 'staging' ? '#0ea5e9' : '#475569'
                        }
                        strokeWidth={activeNodeId === 'staging' ? '2.2' : '1.1'}
                      />
                      <text
                        x="456"
                        y="199"
                        textAnchor="middle"
                        className="fill-slate-900 dark:fill-slate-100 text-[12px] font-semibold"
                      >
                        Staging Scope
                      </text>
                      <text
                        x="456"
                        y="216"
                        textAnchor="middle"
                        className="fill-sky-600 dark:fill-sky-400 text-[10px] font-mono"
                      >
                        Python 3.10 · Coexists
                      </text>
                    </g>
                  </svg>
                </div>

                {/* Selected Node Details Bar */}
                <div className="pt-1 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="font-semibold text-slate-900 dark:text-slate-100">
                      {activeNode.label}{' '}
                      <span className="font-normal text-slate-500 dark:text-slate-400">
                        · {activeNode.role}
                      </span>
                    </div>
                    <span className="font-mono text-[11px] text-blue-600 dark:text-blue-400">
                      {activeNode.stateLabel}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
                    {activeNode.note}
                  </p>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-slate-500 dark:text-slate-400 pt-0.5">
                    <span>
                      {activeNode.attribute}: {activeNode.value}
                    </span>
                    <span>{activeNode.validWindow}</span>
                    <span>{activeNode.source}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* PRODUCT INTRODUCTION */}
        <section
          id="introduction"
          className="border-t border-slate-200/80 dark:border-slate-800/80 bg-white/60 dark:bg-[#090e1a]/70"
        >
          <div className="max-w-6xl mx-auto px-4 sm:px-6 py-16 sm:py-24 mm-reveal">
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-14 items-start">
              <div className="lg:col-span-5 space-y-4">
                <p className="text-xs font-medium text-blue-600 dark:text-blue-400">
                  Product Overview
                </p>
                <h2
                  className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-white"
                  style={{ textWrap: 'balance' }}
                >
                  One Memory Layer. Endless Possibilities.
                </h2>
                <p className="text-sm sm:text-base text-slate-600 dark:text-slate-300 leading-relaxed">
                  Most AI systems simply store text and retrieve whatever looks
                  similar—even when facts have expired, environments differ, or
                  newer updates contradict earlier assumptions.
                </p>
                <p className="text-sm sm:text-base text-slate-600 dark:text-slate-300 leading-relaxed">
                  MemoryMesh introduces a structured memory layer that evaluates
                  every new piece of information against what you already know,
                  keeping teams and AI workflows aligned on accurate truth while
                  preserving the full story behind every change.
                </p>
              </div>

              <div className="lg:col-span-7 divide-y divide-slate-200 dark:divide-slate-800 border-y border-slate-200 dark:border-slate-800">
                {[
                  {
                    outcome: 'Replace',
                    summary:
                      'Promote verified newer updates to current truth while closing earlier records with exact validity end dates.',
                  },
                  {
                    outcome: 'Modify',
                    summary:
                      'Refine existing knowledge when more precise details or narrower environment scopes arrive without losing history.',
                  },
                  {
                    outcome: 'Coexist',
                    summary:
                      'Preserve multiple active values side by side across distinct environments or multi-valued attributes.',
                  },
                  {
                    outcome: 'Reject',
                    summary:
                      'Block stale claims, failed deployments, or unreliable low-trust assertions before they corrupt active knowledge.',
                  },
                ].map((item) => (
                  <div
                    key={item.outcome}
                    className="py-4 sm:py-5 grid grid-cols-1 sm:grid-cols-12 gap-2 sm:gap-4 items-baseline"
                  >
                    <div className="sm:col-span-3 font-semibold text-sm text-slate-900 dark:text-white">
                      {item.outcome}
                    </div>
                    <div className="sm:col-span-9 text-sm text-slate-600 dark:text-slate-300 leading-relaxed">
                      {item.summary}
                    </div>
                  </div>
                ))}

                <div className="py-4 sm:py-5 text-xs sm:text-sm text-slate-500 dark:text-slate-400 leading-relaxed">
                  Also built in: automatic entity and relationship discovery,
                  natural-language retrieval, transparent decision reasoning,
                  and human-in-the-loop manual overrides when your team needs the
                  final word.
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* FEATURE SHOWCASE */}
        <section
          id="features"
          className="max-w-6xl mx-auto px-4 sm:px-6 py-16 sm:py-24 mm-reveal"
        >
          <div className="max-w-2xl space-y-3 mb-10 sm:mb-12">
            <p className="text-xs font-medium text-blue-600 dark:text-blue-400">
              Capabilities
            </p>
            <h2
              className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-white"
              style={{ textWrap: 'balance' }}
            >
              Built for Reliable, Inspectable Long-Term Memory
            </h2>
            <p className="text-sm sm:text-base text-slate-600 dark:text-slate-300 leading-relaxed">
              Every module in MemoryMesh works together around one shared
              memory graph and audit trail—ready to explore directly in the
              application.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-12 gap-4 sm:gap-5">
            {FEATURE_CARDS.map((feature) => {
              const Icon = feature.icon;
              return (
                <article
                  key={feature.key}
                  className={`${feature.span} rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0c1220] p-6 flex flex-col justify-between gap-5 hover:border-blue-400/60 dark:hover:border-blue-500/50 hover:-translate-y-0.5 transition-all duration-150`}
                >
                  <div className="space-y-3">
                    <div className="flex items-center justify-between gap-3">
                      <div className="w-9 h-9 rounded-lg bg-blue-50 dark:bg-blue-950/70 border border-blue-100 dark:border-blue-900/70 text-blue-600 dark:text-blue-400 flex items-center justify-center shrink-0">
                        <Icon className="w-4 h-4" strokeWidth={1.75} />
                      </div>
                      <span className="font-mono text-[11px] text-slate-400 dark:text-slate-500 tabular-nums">
                        {feature.key}
                      </span>
                    </div>

                    <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                      {feature.title}
                    </h3>

                    <p className="text-sm text-slate-600 dark:text-slate-300 leading-relaxed">
                      {feature.description}
                    </p>
                  </div>

                  <div className="pt-3 border-t border-slate-100 dark:border-slate-800/80 text-xs text-slate-500 dark:text-slate-400">
                    {feature.detail}
                  </div>
                </article>
              );
            })}
          </div>
        </section>

        {/* HOW IT WORKS */}
        <section
          id="how-it-works"
          className="border-y border-slate-200/80 dark:border-slate-800/80 bg-white/70 dark:bg-[#090e1a]/80"
        >
          <div className="max-w-6xl mx-auto px-4 sm:px-6 py-16 sm:py-24 mm-reveal">
            <div className="max-w-2xl space-y-3 mb-12">
              <p className="text-xs font-medium text-blue-600 dark:text-blue-400">
                Workflow
              </p>
              <h2
                className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-white"
                style={{ textWrap: 'balance' }}
              >
                How MemoryMesh Keeps Knowledge Accurate
              </h2>
              <p className="text-sm sm:text-base text-slate-600 dark:text-slate-300 leading-relaxed">
                Three clear stages turn raw operational text and structured
                records into a reliable, verifiable timeline.
              </p>
            </div>

            <div className="relative">
              {/* Connecting Horizontal Line on Desktop */}
              <div
                aria-hidden="true"
                className="hidden lg:block absolute top-11 left-[16%] right-[16%] h-px"
              >
                <svg className="w-full h-3 overflow-visible" preserveAspectRatio="none">
                  <line
                    x1="0%"
                    y1="5"
                    x2="100%"
                    y2="5"
                    stroke="currentColor"
                    className="text-blue-500/40 dark:text-blue-400/35 mm-edge-flow"
                    strokeWidth="2"
                  />
                </svg>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 relative z-10">
                {WORKFLOW_STEPS.map((item, idx) => (
                  <div
                    key={item.step}
                    className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0c1220] p-6 space-y-4"
                  >
                    <div className="flex items-center justify-between">
                      <span className="inline-flex items-center justify-center w-9 h-9 rounded-lg bg-blue-600 text-white font-mono text-xs font-semibold tabular-nums">
                        {item.step}
                      </span>
                      <span className="text-xs text-slate-400 dark:text-slate-500 font-mono">
                        {idx === 0
                          ? 'Text · Log · JSON · CSV'
                          : idx === 1
                            ? 'Extract · Match · Decide'
                            : 'Query · Graph · Audit'}
                      </span>
                    </div>

                    <h3 className="text-lg font-semibold text-slate-900 dark:text-white">
                      Step {idx + 1}: {item.title}
                    </h3>

                    <p className="text-sm text-slate-600 dark:text-slate-300 leading-relaxed">
                      {item.description}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </section>

        {/* WHY MEMORYMESH? */}
        <section
          id="why-memorymesh"
          className="max-w-6xl mx-auto px-4 sm:px-6 py-16 sm:py-24 mm-reveal"
        >
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-12 items-start">
            <div className="lg:col-span-6 space-y-5">
              <p className="text-xs font-medium text-blue-600 dark:text-blue-400">
                Why MemoryMesh
              </p>
              <h2
                className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900 dark:text-white"
                style={{ textWrap: 'balance' }}
              >
                An Intelligent Memory Infrastructure Layer—Not Just Another
                Chatbot
              </h2>
              <p className="text-sm sm:text-base text-slate-600 dark:text-slate-300 leading-relaxed">
                Chatbots and vector stores only append fragments and hope the
                right one surfaces. MemoryMesh treats long-term knowledge as
                versioned, provenance-tracked state.
              </p>

              <ul className="space-y-4 pt-2">
                {DIFFERENTIATORS.map((diff) => (
                  <li key={diff.title} className="flex items-start gap-3">
                    <span className="mt-0.5 w-5 h-5 rounded-md bg-blue-50 dark:bg-blue-950/80 border border-blue-200 dark:border-blue-800/80 text-blue-600 dark:text-blue-400 flex items-center justify-center shrink-0">
                      <Check className="w-3.5 h-3.5" strokeWidth={2} />
                    </span>
                    <div>
                      <div className="text-sm font-semibold text-slate-900 dark:text-white">
                        {diff.title}
                      </div>
                      <p className="text-xs sm:text-sm text-slate-600 dark:text-slate-300 leading-relaxed mt-0.5">
                        {diff.body}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            </div>

            <div className="lg:col-span-6 space-y-5">
              <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0c1220] overflow-hidden">
                <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between">
                  <span className="text-sm font-semibold text-slate-900 dark:text-white">
                    Conventional AI Memory vs. MemoryMesh
                  </span>
                  <GitBranch
                    className="w-4 h-4 text-blue-600 dark:text-blue-400"
                    strokeWidth={1.75}
                  />
                </div>

                <div className="divide-y divide-slate-100 dark:divide-slate-800/80 text-xs sm:text-sm">
                  {[
                    {
                      aspect: 'When facts change',
                      conventional: 'Stores conflicting chunks side by side',
                      memorymesh:
                        'Replaces current truth and archives history with valid_to',
                    },
                    {
                      aspect: 'Conflict resolution',
                      conventional: 'Left to prompt guesswork at answer time',
                      memorymesh:
                        'Resolved deterministically via source trust & timestamps',
                    },
                    {
                      aspect: 'Point-in-time queries',
                      conventional: 'Cannot reconstruct what was true earlier',
                      memorymesh:
                        'Full chronological timeline and As-Of date retrieval',
                    },
                    {
                      aspect: 'Downstream impact',
                      conventional: 'No awareness of service dependencies',
                      memorymesh:
                        'Flags dependent apps and services on upstream updates',
                    },
                    {
                      aspect: 'Human control',
                      conventional: 'Manual SQL edits or deleting documents',
                      memorymesh:
                        'Auditable Human Override with reversible undo',
                    },
                  ].map((row) => (
                    <div
                      key={row.aspect}
                      className="p-4 sm:px-5 grid grid-cols-1 sm:grid-cols-12 gap-2 sm:gap-3"
                    >
                      <div className="sm:col-span-4 font-semibold text-slate-900 dark:text-slate-100">
                        {row.aspect}
                      </div>
                      <div className="sm:col-span-4 text-slate-500 dark:text-slate-400">
                        {row.conventional}
                      </div>
                      <div className="sm:col-span-4 font-medium text-blue-700 dark:text-blue-300">
                        {row.memorymesh}
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0c1220] p-5 flex items-start gap-3.5">
                <Clock
                  className="w-5 h-5 text-violet-600 dark:text-violet-400 shrink-0 mt-0.5"
                  strokeWidth={1.75}
                />
                <div className="space-y-1">
                  <div className="text-sm font-semibold text-slate-900 dark:text-white">
                    Verified with Built-In Evaluation
                  </div>
                  <p className="text-xs sm:text-sm text-slate-600 dark:text-slate-300 leading-relaxed">
                    Launch directly into the MemoryMesh workspace to test the
                    guided Python 3.10 → 3.12 evolution scenario, inspect the
                    live memory graph, or run the Evaluation Suite on your own
                    ingested records.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* FINAL CALL TO ACTION */}
        <section className="max-w-6xl mx-auto px-4 sm:px-6 pb-16 sm:pb-24 mm-reveal">
          <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-gradient-to-br from-white via-slate-50 to-blue-50/70 dark:from-[#0e1628] dark:via-[#0b1120] dark:to-[#111936] p-8 sm:p-12 text-center space-y-5">
            <h2
              className="text-2xl sm:text-4xl font-bold tracking-tight text-slate-900 dark:text-white max-w-2xl mx-auto"
              style={{ textWrap: 'balance' }}
            >
              Ready to Take Control of Your AI Memory?
            </h2>
            <p className="text-sm sm:text-base text-slate-600 dark:text-slate-300 max-w-xl mx-auto leading-relaxed">
              Bring your information together, understand how it evolves, and
              make your knowledge work smarter.
            </p>
            <div className="pt-2">
              <button
                type="button"
                onClick={onOpenApp}
                className="inline-flex items-center justify-center gap-2 px-7 py-3.5 text-sm font-semibold text-white bg-blue-600 rounded-lg hover:bg-blue-700 hover:-translate-y-0.5 whitespace-nowrap shrink-0 transition-all duration-150"
              >
                <span>Get Started with MemoryMesh</span>
                <ArrowRight className="w-4 h-4" strokeWidth={2} />
              </button>
            </div>
          </div>
        </section>
      </main>

      {/* MINIMAL PROFESSIONAL FOOTER */}
      <footer className="border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-[#070b14]">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-10 flex flex-col sm:flex-row sm:items-center justify-between gap-6">
          <div className="space-y-2 max-w-md">
            <div className="inline-flex items-center gap-2.5">
              <span className="w-6 h-6 rounded-md bg-blue-600 text-white flex items-center justify-center font-bold text-[11px] shrink-0">
                M
              </span>
              <span className="text-sm font-bold tracking-tight text-slate-900 dark:text-slate-100">
                MemoryMesh
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">
              Conflict-aware long-term AI memory infrastructure with temporal
              history, provenance tracking, and human-in-the-loop control.
            </p>
          </div>

          <nav
            aria-label="Footer navigation"
            className="flex flex-wrap items-center gap-x-6 gap-y-2 text-xs font-medium text-slate-600 dark:text-slate-300"
          >
            <a
              href="#features"
              onClick={(e) => {
                e.preventDefault();
                scrollToSection('features');
              }}
              className="hover:text-slate-900 dark:hover:text-white hover:underline underline-offset-4 whitespace-nowrap"
            >
              Features
            </a>
            <a
              href="#how-it-works"
              onClick={(e) => {
                e.preventDefault();
                scrollToSection('how-it-works');
              }}
              className="hover:text-slate-900 dark:hover:text-white hover:underline underline-offset-4 whitespace-nowrap"
            >
              How It Works
            </a>
            <button
              type="button"
              onClick={onOpenApp}
              className="text-blue-600 dark:text-blue-400 font-semibold hover:underline underline-offset-4 whitespace-nowrap"
            >
              Open Application
            </button>
          </nav>
        </div>
      </footer>
    </div>
  );
}
