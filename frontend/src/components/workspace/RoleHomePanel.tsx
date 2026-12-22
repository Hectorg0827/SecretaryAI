import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { formatDue, workspace, type RoleHome, type TeamTask } from '../../lib/workspace';

type Row = Record<string, unknown>;
const text = (value: unknown) => (value == null || value === '' ? '—' : String(value));

/** Role-based Lola home: only the data the signed-in role is allowed to see. */
export function RoleHomePanel() {
  const [home, setHome] = useState<RoleHome | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    workspace.home().then((h) => {
      if (cancelled) return;
      // Show nothing rather than guess when the response is not the expected shape.
      if (h && h.config && h.data && h.data.my_tasks && h.data.my_tasks.summary) setHome(h);
      else setFailed(true);
    })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  if (failed) return null;
  if (!home) return <p role="status" className="lola-home__hint">Loading your workspace…</p>;
  const { config, data } = home;
  const tasks = data.my_tasks;
  const section = (name: string) => data[name] as Row | undefined;
  const rows = (value: unknown) => (Array.isArray(value) ? value as Row[] : []);

  return (
    <section className="lola-home__overview" aria-labelledby="role-home-title">
      <div className="lola-home__section-heading">
        <div>
          <p className="lola-home__section-kicker">YOUR DESK</p>
          <h2 id="role-home-title">{config.title}</h2>
          <p className="lola-home__hint">{config.greeting}</p>
        </div>
      </div>
      <p role="status">
        <Link to="/tasks">My tasks</Link>: {tasks.summary.open} open, {tasks.summary.overdue} overdue
      </p>
      <ul aria-label="Next tasks">
        {tasks.next.map((t: TeamTask) => <li key={t.id}>{t.title} · {formatDue(t.due_at)}</li>)}
      </ul>

      {section('my_accounts') && (
        <div aria-label="My accounts">
          <h3>My accounts</h3>
          <ul>{rows(section('my_accounts')?.accounts).map((a) => (
            <li key={text(a.id)}>{text(a.name)} · {text(a.health_status)} · last order {text(a.last_order_date)}</li>
          ))}</ul>
          <p className="lola-home__hint">{text(section('my_accounts')?.note)}</p>
        </div>
      )}
      {section('inbound') && (
        <div aria-label="Inbound">
          <h3>Inbound orders</h3>
          <ul>{rows(section('inbound')?.inbound_orders).map((o) => (
            <li key={text(o.id)}>{text(o.po_number)} · {text(o.supplier_ref)} · {text(o.status)}</li>
          ))}</ul>
          <p>{rows(section('inbound')?.pending_receipts).length} receipts waiting for approval</p>
        </div>
      )}
      {section('compliance_calendar') && (
        <div aria-label="Compliance calendar">
          <h3>Compliance calendar</h3>
          <ul>{rows(section('compliance_calendar')?.items).map((i, n) => (
            <li key={n}>{text(i.item_name)} · {text(i.state_code)} · expires {text(i.expiry_date)}</li>
          ))}</ul>
          <p className="lola-home__hint">{text(section('compliance_calendar')?.note)}</p>
        </div>
      )}
      {section('ar_ap') && (
        <div aria-label="Receivables and payables">
          <h3>Receivables & payables</h3>
          {Object.entries((section('ar_ap')?.sections ?? {}) as Record<string, Row>).map(([k, s]) => (
            <p key={k}>{k.toUpperCase()}: {text(s.open_count)} open, {text(s.overdue_count)} overdue</p>
          ))}
          <p className="lola-home__hint">{text(section('ar_ap')?.note)}</p>
        </div>
      )}
      <p><Link to="/knowledge">Ask Lola how we do things</Link></p>
    </section>
  );
}
