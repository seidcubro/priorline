/**
 * Who is coming to the site, for me and nobody else.
 *
 * The counts already existed behind /visits/summary and the only way to read
 * them was to ask for a query to be run. This is the same numbers as a page.
 * It is not linked from anywhere and asks not to be indexed, and it shows
 * nothing without the read-only key, which is typed in each time and kept in
 * memory only: the privacy page says nothing is saved in a browser and that
 * holds here too.
 */
import { useState } from "react";
import PageTitle from "../components/PageTitle";
import { API_BASE } from "../api";
import { usePageMeta } from "../lib/page-meta";

// The day the board began giving Elite to the picks with the best chance.
// Elite graded from here on is the forward record of that rule: not the
// season as published, and not the season re-ranked after the fact.
const ELITE_RULE_LIVE = "2026-12-20";

type Row = Record<string, string | number | null>;
type Summary = {
  days: number; views: number; visitors: number; returning: number; sessions: number;
  median_seconds: number | null; phones: number;
  home_sessions?: number; home_to_board?: number;
  previous?: { visitors: number; views: number; returning: number; sessions: number };
  sources: Row[]; campaigns: Row[]; pages: Row[]; daily: Row[]; events: Row[]; notes: string[];
};

function Table({ title, rows, cols }: { title: string; rows: Row[]; cols: [string, string][] }) {
  return (
    <section>
      <h2>{title}</h2>
      {rows.length === 0 ? (
        <p className="ps-empty">Nothing recorded yet.</p>
      ) : (
        <div className="ps-tablewrap">
          <div className="ps-tablescroll">
            <table className="ps-table is-stats">
              <thead>
                <tr>{cols.map(([, label]) => <th key={label}>{label}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    {cols.map(([key, label]) => <td key={label} data-label={label}>{r[key] ?? "-"}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

export default function Growth() {
  usePageMeta({ title: "Growth | PriorLine", description: "Private.", noindex: true });
  const [key, setKey] = useState("");
  const [days, setDays] = useState(28);
  const [data, setData] = useState<Summary | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [elite, setElite] = useState<{ picks: number; hit_rate: number } | null>(null);

  async function load(span: number) {
    setDays(span);
    setErr(null);
    try {
      const r = await fetch(`${API_BASE}/visits/summary?days=${span}`, {
        headers: { "X-Visits-Token": key },
      });
      if (!r.ok) throw new Error(r.status === 401 || r.status === 403 ? "That key was refused." : `The API answered ${r.status}.`);
      setData(await r.json());
      const t = await fetch(`${API_BASE}/record/by_tier?source=live&since=${ELITE_RULE_LIVE}`).then((x) => x.json());
      // An API that does not echo the date did not filter by it.
      setElite(t.since ? t.tiers.find((x: { edge_tier: string }) => x.edge_tier === "elite") ?? { picks: 0, hit_rate: 0 } : null);
    } catch (e) {
      setData(null);
      setErr(e instanceof Error ? e.message : "Could not load.");
    }
  }

  // Against the same number of days before. Under 30 visitors either way is too few to call.
  const change = (now: number, was: number | undefined) =>
    was == null ? "" : now + was < 30 ? ` (was ${was}, too few to compare)` : ` (was ${was})`;

  const stat = (label: string, value: string | number, sub: string) => (
    <div className="ps-stat" key={label}>
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      <div className="sub">{sub}</div>
    </div>
  );

  return (
    <>
      <PageTitle lead="Site" accent="growth" />
      <form
        className="ps-filters"
        onSubmit={(e) => {
          e.preventDefault();
          void load(days);
        }}
      >
        <input
          className="grow"
          type="password"
          autoComplete="off"
          placeholder="Visits key"
          aria-label="Visits key"
          value={key}
          onChange={(e) => setKey(e.target.value)}
        />
        {[1, 7, 28, 90].map((d) => (
          <button
            key={d}
            type="button"
            className={`ps-viewtab${data && days === d ? " is-active" : ""}`}
            disabled={!key}
            onClick={() => void load(d)}
          >
            {d === 1 ? "Today" : `${d} days`}
          </button>
        ))}
      </form>
      {err && <p className="ps-empty" role="alert">{err}</p>}
      {data && (
        <>
          <section className="ps-statgrid" aria-label="Totals">
            {stat("Visitors", data.visitors, `${data.views} page views${change(data.visitors, data.previous?.visitors)}`)}
            {stat(
              "Home to board",
              data.home_sessions ? `${Math.round((100 * (data.home_to_board ?? 0)) / data.home_sessions)}%` : "-",
              `${data.home_to_board ?? 0} of ${data.home_sessions ?? 0} visits that began on the home page`,
            )}
            {stat("Pages a visitor", data.visitors ? (data.views / data.visitors).toFixed(1) : "-", `${data.sessions} sessions`)}
            {elite && stat(
              "Elite since the new rule",
              `${Math.round(elite.hit_rate * elite.picks)}-${elite.picks - Math.round(elite.hit_rate * elite.picks)}`,
              elite.picks < 100 ? `since ${ELITE_RULE_LIVE}, too few to judge` : `since ${ELITE_RULE_LIVE}`,
            )}
            {stat("Came back", data.returning, `on another day that week${change(data.returning, data.previous?.returning)}`)}
            {stat("On a phone", data.visitors ? `${Math.round((100 * data.phones) / data.visitors)}%` : "-", `${data.phones} visitors`)}
            {stat("Time on a page", data.median_seconds == null ? "-" : `${Math.round(data.median_seconds)}s`, "median")}
          </section>
          <Table title="By day" rows={[...data.daily].reverse()} cols={[["day", "Day"], ["visitors", "Visitors"], ["views", "Views"]]} />
          <Table title="Where they came from" rows={data.sources} cols={[["source", "Source"], ["visitors", "Visitors"], ["views", "Views"], ["sessions", "Sessions"]]} />
          <Table title="Tagged links" rows={data.campaigns} cols={[["campaign", "Tag"], ["visitors", "Visitors"], ["views", "Views"]]} />
          <Table title="Pages" rows={data.pages} cols={[["path", "Page"], ["views", "Views"], ["visitors", "Visitors"], ["landings", "Arrived here"], ["median_seconds", "Seconds"]]} />
          <Table title="What they did" rows={data.events} cols={[["name", "Action"], ["count", "Times"]]} />
          <ul>
            {data.notes.map((n) => <li key={n}>{n}</li>)}
            <li>Seconds on a page stop when the visitor moves to another page, so a short time on the home page includes everyone who clicked straight through to the board.</li>
          </ul>
        </>
      )}
    </>
  );
}
