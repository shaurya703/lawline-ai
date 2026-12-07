import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowDown, ArrowLeftRight, ArrowRight, MessageSquareText } from "lucide-react";
import { api, type MapRow, type PassageStatus, type Transition, type TransitionCoverage } from "@/lib/api";
import { useFetch } from "@/lib/hooks";
import { Bullets, Button, Callout, Caption, Card, Chip, ErrorBox, Field, H3, Input, Page, PinButton, Section, Select, Skeleton, StatusLine, Tabs, Tag } from "@/components/ui";
import { Chart, C } from "@/lib/plotly";

const CODES = [["IPC", "Indian Penal Code, 1860 → Bharatiya Nyaya Sanhita, 2023"], ["CRPC", "Code of Criminal Procedure, 1973 → Bharatiya Nagarik Suraksha Sanhita, 2023"], ["IEA", "Indian Evidence Act, 1872 → Bharatiya Sakshya Adhiniyam, 2023"], ["BNS", "BNS 2023 → IPC 1860 (reverse)"], ["BNSS", "BNSS 2023 → CrPC 1973 (reverse)"], ["BSA", "BSA 2023 → Evidence Act 1872 (reverse)"]];
const QUICK = [["IPC", "302"], ["IPC", "420"], ["IPC", "498A"], ["IPC", "376"], ["IPC", "124A"], ["CRPC", "438"], ["CRPC", "154"], ["IEA", "65B"], ["BNS", "103"]];
const SHORT: Record<string, string> = { "Indian Penal Code, 1860": "IPC", "Bharatiya Nyaya Sanhita, 2023": "BNS", "Code of Criminal Procedure Act, 1973": "CrPC", "Bharatiya Nagarik Suraksha Sanhita, 2023": "BNSS", "Indian Evidence Act, 1872": "IEA", "Bharatiya Sakshya Adhiniyam, 2023": "BSA" };
const clean = (t: string) => t.replace(/^.*?—\s*(Section|Article) \S+\.\s*/, "").replace(/^Section \S+ of the [^.]+\.\s*/, "");
const codeOf = (act: string) => act.startsWith("Indian Penal") ? "IPC" : act.startsWith("Code") ? "CRPC" : "IEA";
const REVERSE = new Set(["BNS", "BNSS", "BSA"]);
/** "The curated table maps 92 of the IPC's 511 numbered sections, 32 of the CrPC's 484 and 20 of the Evidence Act's 167." */
function describeCoverage(c: TransitionCoverage | null | undefined): string {
  if (!c) return "";
  const rows = ["IPC", "CrPC", "IEA"].flatMap(code => { const e = Object.entries(c).find(([k]) => SHORT[k] === code); const v = e?.[1]; return v && typeof v === "object" ? [{ code: code === "IEA" ? "Evidence Act" : code, ...v }] : []; });
  if (!rows.length) return "";
  const parts = rows.map((v, i) => `${v.mapped_sections} of the ${v.code}'s ${v.numbered_sections}${i === 0 ? " numbered sections" : ""}`);
  return `The curated table maps ${parts.length > 1 ? parts.slice(0, -1).join(", ") + " and " + parts[parts.length - 1] : parts[0]}.`;
}
const NAME: Record<string, string> = { IPC: "IPC", CRPC: "CrPC", IEA: "Evidence Act", BNS: "BNS", BNSS: "BNSS", BSA: "BSA" };

export default function TransitionPage() {
  const [params, setParams] = useSearchParams(); const act = params.get("act") ?? "IPC"; const section = params.get("section") ?? "302";
  const [a, setA] = useState(act); const [s, setS] = useState(section); const [tab, setTab] = useState<"bridge" | "map">("bridge"); const [filter, setFilter] = useState("");
  const [seen, setSeen] = useState(act + " " + section); if (seen !== act + " " + section) { setSeen(act + " " + section); setA(act); setS(section); }   // the form follows the URL on Back and Forward
  const t = useFetch(() => api.get<Transition>(`/transition?act=${encodeURIComponent(act)}&section=${encodeURIComponent(section)}`), [act, section]);
  const map = useFetch(() => api.get<MapRow[]>("/transition/map"));
  const cov = useFetch(() => api.get<TransitionCoverage>("/transition/coverage"));
  const rows = useMemo(() => (map.data ?? []).filter(r => !filter || (r.old_section + " " + r.new_sections.join(" ") + " " + r.concepts.join(" ") + " " + r.old_act).toLowerCase().includes(filter.toLowerCase())), [map.data, filter]);
  const d = t.data;
  const sankey = useMemo(() => { const rs = (map.data ?? []).filter(r => r.old_act.startsWith("Indian Penal")).slice(0, 60); const labels = [...rs.map(r => `IPC ${r.old_section}`), ...Array.from(new Set(rs.flatMap(r => r.new_sections.map(n => `BNS ${n}`))))]; const idx = (l: string) => labels.indexOf(l); return { labels, source: rs.flatMap(r => r.new_sections.map(() => idx(`IPC ${r.old_section}`))), target: rs.flatMap(r => r.new_sections.map(n => idx(`BNS ${n}`))) }; }, [map.data]);
  const go = (x: string, y: string) => { setA(x); setS(y); setParams({ act: x, section: y }); };
  // How much of each old code the curated table covers: "92 of the IPC's 511 numbered sections" (GET /transition/coverage).
  const c = d?.coverage ?? cov.data;
  const coverageText = describeCoverage(c);
  // mapping says why there is no counterpart: the table does not cover the section, or the section has none.
  const unmapped = d?.mapping === "no_counterpart"
    ? <Callout tone="warn" title="No counterpart in the 2023 code">{d.note}</Callout>
    : <Callout tone="warn" title="No curated mapping">{d?.note ?? `LawLine's table does not map ${NAME[act] ?? act} section ${section}. That does not mean it has no counterpart: check an official correspondence table.`}</Callout>;
  return (
    <Page title="IPC → BNS Bridge" desc="India replaced the IPC, the CrPC and the Evidence Act on 1 July 2024. Enter a section of an old or a new code to see its counterpart in LawLine's curated table, read both texts side by side, and see what changed.">
      <Tabs value={tab} onChange={setTab} items={[{ id: "bridge", label: "Bridge" }, { id: "map", label: "Full map", count: map.data?.length }]} />
      {tab === "bridge" ? (<>
        <Card>
          <form className="grid items-end gap-3 md:grid-cols-[minmax(0,1fr)_140px_auto]" onSubmit={e => { e.preventDefault(); setParams({ act: a, section: s.trim().toUpperCase() }); }}>
            <Field label="Code"><Select value={a} onChange={e => setA(e.target.value)}>{CODES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>
            <Field label="Section"><Input value={s} onChange={e => setS(e.target.value)} placeholder="e.g. 302" /></Field>
            <Button type="submit" variant="primary"><ArrowLeftRight className="h-4 w-4" aria-hidden />Bridge</Button>
          </form>
          <div className="mt-4 flex flex-wrap items-center gap-2"><Caption>Common lookups</Caption>{QUICK.map(([x, y]) => <Chip key={x + y} active={act === x && section === y} onClick={() => go(x, y)} className="num">{x} {y}</Chip>)}</div>
          {coverageText && <Caption className="mt-3 border-t border-line pt-3">{coverageText} Other sections have no curated mapping yet.</Caption>}
        </Card>
        {t.error ? <ErrorBox error={t.error} /> : t.loading || !d ? <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_40px_minmax(0,1fr)]"><Skeleton className="h-80" /><div /><Skeleton className="h-80" /></div> : (<>
          <div className="grid items-start gap-4 md:grid-cols-[minmax(0,1fr)_40px_minmax(0,1fr)]">
            {d.old ? <Panel title={`${SHORT[d.old.act] ?? d.old.act} · Section ${d.old.section}`} sub={d.old.act} text={clean(d.old.text)} doc={d.old.doc_id} status={d.old.status} /> : REVERSE.has(act) ? unmapped : <Callout tone="warn" title="No source provision found">Nothing in the corpus matches that code and section number.</Callout>}
            <div className="flex items-center justify-center text-ink-3 md:pt-10" aria-hidden><ArrowRight className="hidden h-5 w-5 md:block" /><ArrowDown className="h-5 w-5 md:hidden" /></div>
            <div className="space-y-4">{d.new.length ? d.new.map(n => <Panel key={n.doc_id} title={`${SHORT[n.act] ?? n.act} · Section ${n.section}`} sub={n.act} text={clean(n.text)} doc={n.doc_id} status={n.status} />) : (REVERSE.has(act) ? <Callout tone="warn" title="No provision found">Nothing in the corpus matches that code and section number.</Callout> : unmapped)}</div>
          </div>
          {d.mapping === "curated" && d.note && <Callout tone="info" title="Note on this mapping">{d.note}</Callout>}
          {d.diff && <Section title="What changed" desc="Written by the model from the two texts above. Check it against them before relying on it."
            actions={<><PinButton labelled kind="comparison" title={`${act} ${section} → 2023 code`} body={`${d.diff.summary}\n\nChanges:\n${d.diff.changes.map(c => "- " + c).join("\n")}`} meta={{ to: `/app/transition?act=${encodeURIComponent(act)}&section=${encodeURIComponent(section)}` }} /><Link to={`/app/counsel?q=${encodeURIComponent(`What changed between ${act} section ${section} and its BNS/BNSS/BSA equivalent?`)}`}><Button size="sm"><MessageSquareText className="h-4 w-4" aria-hidden />Ask Counsel</Button></Link></>}>
            <p className="max-w-[72ch] text-[15px] text-ink">{d.diff.summary}</p>
            <div className="mt-5 grid gap-x-10 gap-y-6 md:grid-cols-2">
              <div><H3 className="mb-2">Changed</H3>{d.diff.changes.length ? <Bullets items={d.diff.changes} /> : <Caption>Nothing of substance.</Caption>}</div>
              <div><H3 className="mb-2">Unchanged</H3>{d.diff.unchanged.length ? <Bullets items={d.diff.unchanged} className="text-ink-2" /> : <Caption>Nothing listed.</Caption>}</div>
            </div>
            <dl className="mt-5 grid overflow-hidden rounded-lg border border-line sm:grid-cols-2">
              <div className="border-b border-line p-4 sm:border-b-0 sm:border-r"><dt className="text-[12.5px] text-ink-3">Punishment before</dt><dd className="mt-1 text-[14px] text-ink">{d.diff.severity_old || "Not stated"}</dd></div>
              <div className="p-4"><dt className="text-[12.5px] text-ink-3">Punishment now</dt><dd className="mt-1 text-[14px] text-ink">{d.diff.severity_new || "Not stated"}</dd></div>
            </dl>
            {d.concepts.length > 0 && <div className="mt-4 flex flex-wrap gap-1.5">{d.concepts.map(c => <Tag key={c}>{c}</Tag>)}</div>}
          </Section>}
        </>)}
      </>) : (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_400px]">
          <Section flush title="Every curated mapping" desc="Hand-made from LawLine's concept table, not the full official correspondence. Select a row to open it in the bridge." actions={<Input aria-label="Filter the map" value={filter} onChange={e => setFilter(e.target.value)} placeholder="Filter: 420, bail, evidence…" className="h-8 w-56 text-[13px]" />}>
            {map.error ? <div className="px-5 pb-5"><ErrorBox error={map.error} /></div> : !map.data ? <div className="px-5 pb-5"><Skeleton className="h-96" /></div> : (<>
              <div className="max-h-[620px] overflow-auto"><table className="tbl"><thead className="sticky"><tr><th className="pl-5">Old code</th><th>2023 code</th><th className="pr-5">Concepts</th></tr></thead>
                <tbody>{rows.map(r => <tr key={r.old_act + r.old_section} className="row-link" onClick={() => { go(codeOf(r.old_act), r.old_section); setTab("bridge"); }}>
                  <td className="mono pl-5 text-ink">{SHORT[r.old_act]} {r.old_section}</td><td className="mono text-ink">{SHORT[r.new_act]} {r.new_sections.join(", ")}</td><td className="pr-5 text-ink-3">{r.concepts.slice(0, 3).join(" · ")}</td></tr>)}</tbody></table></div>
              <Caption className="num border-t border-line px-5 py-3">{rows.length.toLocaleString()} {rows.length === 1 ? "mapping" : "mappings"}{filter ? ` of ${map.data.length}` : ""}. {coverageText} Sections not listed have no curated mapping yet.</Caption>
            </>)}
          </Section>
          <Section title="IPC to BNS flow" desc="The first sixty IPC mappings. Several old sections often merge into one new section.">
            {map.data ? <>
              <Chart height={600} data={[{ type: "sankey", arrangement: "snap", node: { pad: 6, thickness: 10, line: { width: 0 }, label: sankey.labels, color: sankey.labels.map(l => l.startsWith("IPC") ? C.muted : C.primary) }, link: { source: sankey.source, target: sankey.target, value: sankey.source.map(() => 1), color: "rgba(107,113,124,.16)" } } as never]} layout={{ margin: { l: 4, r: 4, t: 8, b: 8 }, font: { size: 10 } }} />
              <ul className="mt-2 flex gap-4 text-[12.5px] text-ink-3"><li className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: C.muted }} aria-hidden />IPC, 1860</li><li className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: C.primary }} aria-hidden />BNS, 2023</li></ul>
            </> : <Skeleton className="h-[600px]" />}
          </Section>
        </div>)}
    </Page>
  );
}

function Panel({ title, sub, text, doc, status }: { title: string; sub: string; text: string; doc?: string; status?: PassageStatus | null }) {
  return (
    <Card as="article">
      <h2 className="font-serif text-[20px] font-medium leading-tight text-ink">{title}</h2>
      <Caption className="mt-0.5">{sub}</Caption>
      {status && <StatusLine status={status} className="mt-2" />}
      <p className="statute-sm mt-3 max-h-80 overflow-auto pr-1">{text}</p>
      {doc && <Link to={`/app/provisions?doc=${encodeURIComponent(doc)}`} className="link mt-3 inline-block text-[13px]">Open in Provision Explorer</Link>}
    </Card>
  );
}
