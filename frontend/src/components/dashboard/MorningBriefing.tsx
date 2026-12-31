import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api, type BriefingEntryV1, type BriefingSectionV1, type BriefingTodayResponseV1 } from '../../lib/api';
import { BRIEFING_SECTIONS, verifiedBriefingToday } from '../../lib/sourceEvidence';
import { useAuth } from '../../hooks/useAuth';
import { localeFor, useT, type TranslationKey } from '../../lib/i18n';
import { AlertActionBar } from '../lola/AlertActionBar';

type BriefingState = { status: 'loading' | 'ready' | 'unavailable'; data: BriefingTodayResponseV1 | null };

const SECTION_TEXT: Record<BriefingSectionV1, TranslationKey> = {
  red_alerts: 'mb.empty.red_alerts',
  yellow_alerts: 'mb.empty.yellow_alerts',
  opportunities: 'mb.empty.opportunities',
  scoreboard: 'mb.empty.scoreboard',
  todays_priorities: 'mb.empty.todays_priorities',
  actions_taken: 'mb.empty.actions_taken',
};

function Entries({ section, data }: { section: BriefingSectionV1; data: BriefingTodayResponseV1 }) {
  const { t, lang } = useT();
  const entries: BriefingEntryV1[] = data.sections[section];
  if (!entries.length) return <p>{t(SECTION_TEXT[section])}</p>;
  return <ul className="space-y-3">
    {entries.map((entry) => <li key={entry.entry_id} className="space-y-1">
      <p className="font-semibold">{entry.title}</p>
      <p className="text-xs text-amber-800">{entry.status === 'source_unavailable'
        ? t('mb.sourceUnavailable') : entry.status === 'needs_review' ? t('mb.needsReview')
          : t('mb.reportedStatus', { status: entry.status })}</p>
      {entry.evidence.map((evidence) => <p key={`${evidence.source_system}:${evidence.source_record_id}`}
        className="text-[11px] text-slate-600">
        {t('mb.evidence', { source: evidence.source_system, quality: evidence.quality, time: new Date(evidence.fetched_at).toLocaleString(localeFor(lang)), confidence: evidence.confidence })}
      </p>)}
      <AlertActionBar source="briefing" itemId={entry.entry_id} canAct={false} />
    </li>)}
  </ul>;
}

function SourceLine({ children }: { children: ReactNode }) {
  return <p className="mt-auto pt-3 border-t border-slate-100 text-[11px] text-slate-600">{children}</p>;
}

function BriefingCard({ title, tone, children, source, link }: {
  title: string;
  tone: 'red' | 'yellow' | 'green' | 'blue' | 'slate';
  children: ReactNode;
  source: string;
  link?: { to: string; label: string };
}) {
  const bar = { red: 'bg-red-500', yellow: 'bg-amber-500', green: 'bg-emerald-500', blue: 'bg-blue-500', slate: 'bg-slate-500' }[tone];
  return <section className="min-w-0 flex flex-col gap-2 rounded-xl border border-slate-200 bg-white p-4 shadow-sm" aria-label={title}>
    <div className="flex items-center gap-2">
      <span className={`h-2.5 w-2.5 rounded-full ${bar}`} aria-hidden="true" />
      <h3 className="text-sm font-bold text-slate-900">{title}</h3>
    </div>
    <div className="flex-1 text-sm text-slate-700">{children}</div>
    {link && <Link className="inline-flex min-h-6 items-center self-start text-xs font-semibold text-blue-700 underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-blue-600" to={link.to}>{link.label}</Link>}
    <SourceLine>{source}</SourceLine>
  </section>;
}

function SourceUnavailable({ status }: { status: BriefingState['status'] }) {
  const { t } = useT();
  return <p className="text-sm text-amber-800" role="status">
    {status === 'loading' ? t('mb.checkingCanonical') : t('mb.noConclusion')}
  </p>;
}

/** Canonical executive read; browser aggregates are not allowed to synthesize this digest. */
export function MorningBriefing({ needsQuickBooks = false }: { needsQuickBooks?: boolean }) {
  const { role } = useAuth();
  const { t, lang } = useT();
  const [state, setState] = useState<BriefingState>({ status: 'loading', data: null });
  const requestEpoch = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++requestEpoch.current;
    setState({ status: 'loading', data: null });
    try {
      const data = verifiedBriefingToday(await api.briefing.today());
      if (!data || data.audience_role !== role) throw new Error('Briefing contract or role mismatch');
      if (requestId === requestEpoch.current) setState({ status: 'ready', data });
    } catch {
      if (requestId === requestEpoch.current) setState({ status: 'unavailable', data: null });
    }
  }, [role]);

  useEffect(() => {
    void load();
    const tracker = requestEpoch;
    return () => { tracker.current++; };
  }, [load]);

  const data = state.data;
  const status = state.status;
  const contents = (section: BriefingSectionV1) => data
    ? <Entries section={section} data={data} /> : <SourceUnavailable status={status} />;
  const evidenceSource = data ? t('mb.sourcePartial') : t('mb.sourceNone');

  // A setup step, not an outage: skip six empty cards and the error wording.
  if (needsQuickBooks && status === 'unavailable') {
    return <section className="space-y-1" aria-labelledby="briefing-heading">
      <h2 id="briefing-heading" className="text-lg font-bold text-slate-900">{t('mb.title')}</h2>
      <p className="text-sm text-slate-600" role="status">{t('mb.needsQuickBooks')}</p>
    </section>;
  }

  return <section className="space-y-3" aria-labelledby="briefing-heading">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div>
        <h2 id="briefing-heading" className="text-lg font-bold text-slate-900">{t('mb.title')}</h2>
        <p className="text-xs text-slate-600">{t('mb.subtitle')}</p>
      </div>
      <button type="button" onClick={() => void load()} disabled={status === 'loading'}
        className="text-xs rounded-full border border-slate-300 px-3 py-1 text-slate-700 hover:bg-slate-100 disabled:opacity-50">
        {status === 'loading' ? t('mb.checkingSource') : t('mb.retry')}
      </button>
    </div>
    {status === 'unavailable' && <div role="alert" className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
      {t('mb.unavailable')}{' '}
      {t('mb.noInference')}
    </div>}
    {data && <div role="status" data-contract-version={data.contract_version}
      data-source-coverage={data.source_coverage} data-source-quality={data.source_quality}
      data-complete-digest={String(data.complete_digest)} className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
      <strong>{t('mb.partialTitle')}</strong>{' '}
      {t('mb.notVerified')}
      <span className="block mt-1">
        {t('mb.snapshotAge', { time: new Date(data.snapshot_generated_at).toLocaleString(localeFor(lang)), minutes: Math.round(data.snapshot_age_seconds / 60) })}
      </span>
    </div>}
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 2xl:grid-cols-3">
      <BriefingCard title={t('mb.card.red')} tone="red" source={evidenceSource} link={{ to: '/inventory', label: t('mb.link.inventory') }}>
        {contents(BRIEFING_SECTIONS[0])}
      </BriefingCard>
      <BriefingCard title={t('mb.card.yellow')} tone="yellow" source={evidenceSource} link={{ to: '/accounts', label: t('mb.link.accounts') }}>
        {contents(BRIEFING_SECTIONS[1])}
      </BriefingCard>
      <BriefingCard title={t('mb.card.opps')} tone="green" source={evidenceSource}>
        {contents(BRIEFING_SECTIONS[2])}
      </BriefingCard>
      <BriefingCard title={t('mb.card.score')} tone="blue" source={evidenceSource}>
        {contents(BRIEFING_SECTIONS[3])}
      </BriefingCard>
      <BriefingCard title={t('mb.card.decisions')} tone="yellow" source={evidenceSource} link={{ to: '/inbox', label: t('mb.link.inbox') }}>
        {contents(BRIEFING_SECTIONS[4])}
      </BriefingCard>
      <BriefingCard title={t('mb.card.actions')} tone="slate" source={evidenceSource} link={{ to: '/audit-log', label: t('mb.link.audit') }}>
        {contents(BRIEFING_SECTIONS[5])}
      </BriefingCard>
    </div>
  </section>;
}
