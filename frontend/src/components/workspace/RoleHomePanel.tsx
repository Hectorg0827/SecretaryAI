import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { tl, useT } from '../../lib/i18n';
import { formatDue, workspace, type RoleHome, type TeamTask } from '../../lib/workspace';

type Row = Record<string, unknown>;
const text = (value: unknown) => (value == null || value === '' ? '—' : String(value));

/** Role-based Lola home: only the data the signed-in role is allowed to see. */
export function RoleHomePanel() {
  useT();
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
  if (!home) return <p role="status" className="lola-home__hint">{tl('Loading your workspace…', 'Cargando su espacio de trabajo…')}</p>;
  const { config, data } = home;
  const tasks = data.my_tasks;
  const section = (name: string) => data[name] as Row | undefined;
  const rows = (value: unknown) => (Array.isArray(value) ? value as Row[] : []);

  return (
    <section className="lola-home__overview" aria-labelledby="role-home-title">
      <div className="lola-home__section-heading">
        <div>
          <h2 id="role-home-title">{config.title}</h2>
          <p className="lola-home__hint">{config.greeting}</p>
        </div>
      </div>
      <div className="lola-home__desk">
      <p role="status">
        <Link to="/tasks">{tl('My tasks', 'Mis tareas')}</Link>: {tasks.summary.open} {tl('open', 'abiertas')}, {tasks.summary.overdue} {tl('overdue', 'vencidas')}
      </p>
      <ul aria-label={tl('Next tasks', 'Próximas tareas')}>
        {tasks.next.map((t: TeamTask) => <li key={t.id}>{t.title} · {formatDue(t.due_at)}</li>)}
      </ul>

      {section('my_accounts') && (
        <div aria-label={tl('My accounts', 'Mis cuentas')}>
          <h3>{tl('My accounts', 'Mis cuentas')}</h3>
          <ul>{rows(section('my_accounts')?.accounts).map((a) => (
            <li key={text(a.id)}>{text(a.name)} · {text(a.health_status)} · {tl('last order', 'último pedido')} {text(a.last_order_date)}</li>
          ))}</ul>
          <p className="lola-home__hint">{text(section('my_accounts')?.note)}</p>
        </div>
      )}
      {section('inbound') && (
        <div aria-label={tl('Inbound', 'Entradas')}>
          <h3>{tl('Inbound orders', 'Pedidos por recibir')}</h3>
          <ul>{rows(section('inbound')?.inbound_orders).map((o) => (
            <li key={text(o.id)}>{text(o.po_number)} · {text(o.supplier_ref)} · {text(o.status)}</li>
          ))}</ul>
          <p>{rows(section('inbound')?.pending_receipts).length} {tl('receipts waiting for approval', 'recepciones esperan aprobación')}</p>
        </div>
      )}
      {section('compliance_calendar') && (
        <div aria-label={tl('Compliance calendar', 'Calendario de cumplimiento')}>
          <h3>{tl('Compliance calendar', 'Calendario de cumplimiento')}</h3>
          <ul>{rows(section('compliance_calendar')?.items).map((i, n) => (
            <li key={n}>{text(i.item_name)} · {text(i.state_code)} · {tl('expires', 'vence')} {text(i.expiry_date)}</li>
          ))}</ul>
          <p className="lola-home__hint">{text(section('compliance_calendar')?.note)}</p>
        </div>
      )}
      {section('ar_ap') && (
        <div aria-label={tl('Receivables and payables', 'Por cobrar y por pagar')}>
          <h3>{tl('Receivables & payables', 'Por cobrar y por pagar')}</h3>
          {Object.entries((section('ar_ap')?.sections ?? {}) as Record<string, Row>).map(([k, s]) => (
            <p key={k}>{k.toUpperCase()}: {text(s.open_count)} {tl('open', 'abiertas')}, {text(s.overdue_count)} {tl('overdue', 'vencidas')}</p>
          ))}
          <p className="lola-home__hint">{text(section('ar_ap')?.note)}</p>
        </div>
      )}
      <p><Link to="/knowledge">{tl('Ask Lola how we do things', 'Pregunte a Lola cómo hacemos las cosas')}</Link></p>
      </div>
    </section>
  );
}
