import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ChevronRight, ExternalLink, History } from "lucide-react";
import { api, ApiError, longDate, statusLabel, type Proposal, type RegisterRow, type UpdChange, type UpdDiff, type UpdRun, type UpdSource, type UpdStatus } from "@/lib/api";
import { useFetch } from "@/lib/hooks";
import { settings, toast } from "@/lib/store";
import { Button, Callout, Caption, Drawer, Empty, ErrorBox, Field, Input, Modal, Page, Section, Select, Skeleton, Stat, StatStrip, Tabs, Tag } from "@/components/ui";
import { cn } from "@/lib/utils";

/** A route the running API does not have yet (it predates the code that adds it) reads as "nothing here", not as a failure. */
const optional = <T,>(p: Promise<T>): Promise<T | null> => p.catch(e => { if (e instanceof ApiError && e.status === 404) return null; throw e; });
/** "2026-12-06T09:03:34Z" -> "6 December 2026, 09:03 UTC". */
const when = (ts?: string | null) => { if (!ts) return ""; const t = /T(\d{2}:\d{2})/.exec(ts); return longDate(ts) + (t ? `, ${t[1]} UTC` : ""); };
const n = (v?: number | null) => (v ?? 0).toLocaleString();
const RUN_STATUS: Record<string, [string, "ok" | "warn" | "bad" | "info" | "neutral"]> = {
  promoted: ["Promoted", "ok"], no_change: ["No change", "neutral"], rejected: ["Rejected by the gate", "bad"], awaiting_approval: ["Waiting for approval", "warn"],
  rolled_back: ["Rolled back", "info"], dry_run: ["Dry run", "neutral"], failed: ["Failed", "bad"],
};
const runStatus = (s: string) => RUN_STATUS[s] ?? [s.replace(/_/g, " "), "neutral" as const];
/** Words for the admin routes' refusals, so a reader knows what to do next. */
function explain(e: unknown): string {
  if (e instanceof ApiError && e.status === 401) return "The admin token saved in Settings is not the one this API expects. Check it in Settings.";
  if (e instanceof ApiError && e.status === 403) return "This API has no admin token configured, so updates can only be run from the command line.";
  if (e instanceof ApiError && e.status === 409) return "Another update job is running. Wait for it to finish, then try again.";
  return String(e);
}

export default function Updates() {
  const [params, setParams] = useSearchParams();
  const token = settings.use(s => s.adminToken).trim();
  const [tick, setTick] = useState(0); const refresh = () => setTick(t => t + 1);
  const status = useFetch(() => optional(api.get<UpdStatus>("/updates/status")), [tick]);
  const history = useFetch(() => optional(api.get<UpdRun[]>("/updates/history?limit=50")), [tick]);
  const pending = useFetch(() => optional(api.get<Proposal[]>("/updates/pending")), [tick]);
  const st = status.data;
  // While a run is going, look again every ten seconds so the page shows when it finishes.
  useEffect(() => { if (!st?.job) return; const id = setTimeout(refresh, 10000); return () => clearTimeout(id); }, [st]);
  const [busy, setBusy] = useState<string | null>(null); const [adminErr, setAdminErr] = useState<string | null>(null); const [confirmRollback, setConfirmRollback] = useState(false);
  const diff = params.get("diff");
  const openDiff = (doc: string) => setParams(p => { p.set("diff", doc); return p; });
  const closeDiff = () => setParams(p => { p.delete("diff"); return p; });

  const canAdmin = !!token && st?.admin !== false;
  async function act(label: string, path: string, body: unknown, done: (r: unknown) => string) {
    setBusy(label); setAdminErr(null);
    try { const r = await api.admin<unknown>(path, body); toast(done(r)); refresh(); }
    catch (e) { setAdminErr(explain(e)); }
    finally { setBusy(null); }
  }
  const check = () => act("check", "/updates/check", {}, r => { const c = Object.values(r as Record<string, { changed?: boolean }>).filter(x => x.changed).length; return c ? `${c} ${c === 1 ? "source has" : "sources have"} changes waiting` : "Every source is up to date"; });
  const run = () => act("run", "/updates/run", { due_only: false }, () => "Update run started. This page refreshes when it finishes.");
  const rollback = () => { setConfirmRollback(false); void act("rollback", "/updates/rollback", {}, r => { const g = (r as UpdRun).generation; return g ? `Now serving ${g}` : "Now serving the base corpus alone"; }); };

  return (
    <Page title="Law updates" desc="Which corpus the answers come from, where its documents are taken from, what each update run changed, and the Acts and provisions recorded as no longer in force."
      actions={canAdmin && st && <>
        <Button variant="primary" onClick={check} disabled={!!busy || !!st.job}>{busy === "check" ? "Checking…" : "Check now"}</Button>
        <Button onClick={run} disabled={!!busy || !!st.job}>{busy === "run" || st.job ? "Running…" : "Run updates"}</Button>
        {st.generation && <Button variant="danger" onClick={() => setConfirmRollback(true)} disabled={!!busy || !!st.job}>Roll back</Button>}
      </>}>
      {adminErr && <ErrorBox title="The update request was refused." error={adminErr} />}
      {token && st?.admin === false && <Callout tone="warn">An admin token is saved in Settings, but this API was started without one (LAWLINE_ADMIN_TOKEN), so it refuses update actions. Updates are run from the command line; the commands are at the end of this page.</Callout>}

      <Serving s={status} />
      <Sources s={status} admin={canAdmin} onCadence={(source, cadence) => act("cadence", "/updates/cadence", { cadence, source }, () => `Cadence of ${source} set to ${cadence}`)} />
      <Pending p={pending} admin={canAdmin} onDone={refresh} />
      <Runs h={history} onDiff={openDiff} />
      <Register />
      {!canAdmin && <Commands />}

      <Modal open={confirmRollback} onClose={() => setConfirmRollback(false)} title="Roll back the last update?">
        <p className="text-[14px] text-ink-2">The API will serve {st?.generation ? <>the generation before <span className="font-mono text-[13px]">{st.generation}</span></> : "the base corpus"} again. The documents that update added or reworded are offered again by the next run. Nothing is deleted.</p>
        <div className="mt-5 flex justify-end gap-2"><Button variant="ghost" onClick={() => setConfirmRollback(false)}>Cancel</Button><Button variant="danger" onClick={rollback}>Roll back</Button></div>
      </Modal>
      <DiffDrawer doc={diff} onClose={closeDiff} />
    </Page>
  );
}

type Fetched<T> = { data: T | null; error: string | null; loading: boolean };

/* ---------------------------------------------------------------- what is being served */
function Serving({ s }: { s: Fetched<UpdStatus | null> }) {
  if (s.error) return <ErrorBox error={s.error} retry={() => location.reload()} />;
  if (s.loading && !s.data) return <Skeleton className="h-[104px]" />;
  const st = s.data;
  if (!st) return <Empty icon={<History className="h-7 w-7" />} title="This API does not report updates yet" desc="It was started before the update routes were added. Restart it to see what is being served and the update history." />;
  const engine = st.serving === null ? "Not loaded" : (st.serving.generation ?? null) === (st.generation ?? null) ? "Matches" : "Differs";
  return (
    <section aria-labelledby="serving" className="space-y-3">
      <h2 id="serving" className="text-[15px] font-semibold text-ink">What is being served</h2>
      <StatStrip>
        <Stat label="Corpus" value={`Base ${st.base_version}`} sub={st.generation ? `plus update ${st.generation}` : "no updates taken in"} />
        <Stat label="Documents added" value={n(st.counts?.added)} sub="since the base corpus" />
        <Stat label="Documents amended" value={n(st.counts?.amended)} sub="previous wording kept" />
        <Stat label="Last update" value={st.updated_at ? longDate(st.updated_at).replace(/(\d+ \w{3})\w*( \d{4})/, "$1$2") : "None"} sub={st.updated_at ? when(st.updated_at).split(", ")[1] : "base corpus only"} />
        <Stat label="Engine in memory" value={engine} sub={st.serving ? `${n(st.serving.chunks)} passages${st.serving.generation ? ", " + st.serving.generation : ""}` : "loads on the first question"} />
      </StatStrip>
      <Caption>
        {n(st.not_in_force)} Acts and provisions are recorded as not in force; passages from them are tagged wherever they appear. {st.pending ? `${st.pending} statute ${st.pending === 1 ? "change waits" : "changes wait"} for approval.` : ""} The benchmark figures on the other pages were measured on base corpus {st.base_version}; an update does not change them, and each run's own check is listed under Run history.
      </Caption>
      {!st.enabled && <Callout tone="info">Updates are switched off on this deployment (LAWLINE_UPDATES), so the API serves the base corpus alone.</Callout>}
      {engine === "Differs" && <Callout tone="warn">The engine in memory serves {st.serving?.generation ?? "the base corpus"}, but the newest promoted corpus is {st.generation ?? "the base corpus"}. It switches over on its next reload.</Callout>}
      {st.job && <Callout tone="info" title="An update is running">
        Started {when(st.job.started)}{st.job.pid ? ` (process ${st.job.pid})` : ""}. This page checks again every ten seconds.
        {st.job.log && <details className="mt-2"><summary className="cursor-pointer text-[13px] text-ink-2">Latest log lines</summary><pre className="mt-2 max-h-56 overflow-auto whitespace-pre-wrap rounded-md border border-line bg-surface p-3 font-mono text-[11.5px] text-ink-2">{st.job.log}</pre></details>}
      </Callout>}
    </section>
  );
}

/* ------------------------------------------------------------------------------ sources */
function SourceState({ s }: { s: UpdSource }) {
  if (s.error) return <span className="flex flex-col items-start gap-1"><Tag tone="bad">Error</Tag><span className="max-w-[28ch] break-words text-[12px] text-ink-3">{s.error}</span></span>;
  if (s.pending) return <Tag tone="warn">Changes waiting{s.backlog ? ` (${n(s.backlog)} queued)` : ""}</Tag>;
  if (!s.last_checked) return <Tag>Not checked yet</Tag>;
  return <Tag tone="ok">Up to date</Tag>;
}
function Sources({ s, admin, onCadence }: { s: Fetched<UpdStatus | null>; admin: boolean; onCadence: (source: string, cadence: string) => void }) {
  const st = s.data;
  return (
    <Section title="Sources" desc="Where new and amended documents come from, how often each is checked, and what the base corpus took from it." flush>
      {s.loading && !st ? <div className="px-5 pb-5"><Skeleton className="h-40" /></div> : !st?.sources?.length ? <p className="px-5 pb-5 text-[13.5px] text-ink-3">{s.error ? "Could not load the sources." : "No sources are configured."}</p> : (
        <div className="overflow-x-auto"><table className="tbl">
          <thead><tr><th className="pl-5">Source</th><th>What the base corpus holds, and upstream now</th><th>Cadence</th><th>Checked, next due</th><th>State</th><th className="pr-5">How changes are applied</th></tr></thead>
          <tbody>{st.sources.map(x => (
            <tr key={x.name}>
              <td className="min-w-[22ch] pl-5"><a href={x.url} target="_blank" rel="noreferrer" className="link font-medium">{x.label}</a><div className="text-[12px] text-ink-3">{x.kind}{x.licence ? ` · ${x.licence}` : ""}</div></td>
              <td className="min-w-[26ch] max-w-[44ch] text-ink-2">{x.snapshot || "–"}{x.upstream && x.upstream !== "empty" ? <div className="mt-1 break-words text-[12px] text-ink-3">Upstream now: {x.upstream}</div> : null}</td>
              <td>{admin ? <Select aria-label={`Cadence of ${x.label}`} value={x.cadence} onChange={e => onCadence(x.name, e.target.value)} className="h-8 w-[130px] text-[13px]">{st.cadences.map(c => <option key={c}>{c}</option>)}</Select> : x.cadence}</td>
              <td className="whitespace-nowrap">{x.last_checked ? when(x.last_checked) : "Never"}<div className="text-[12px] text-ink-3">next: {x.cadence === "manual" ? "when run by hand" : x.next_due ? when(x.next_due) : "–"}</div></td>
              <td className="whitespace-nowrap"><SourceState s={x} /></td>
              <td className="min-w-[18ch] pr-5">{x.approval ? "A person approves each change" : "Automatic, after the benchmark check"}</td>
            </tr>))}</tbody>
        </table></div>
      )}
    </Section>
  );
}

/* --------------------------------------------------------------------------- pending */
const FIRST_PROPOSALS = 8;
function Pending({ p, admin, onDone }: { p: Fetched<Proposal[] | null>; admin: boolean; onDone: () => void }) {
  const list = p.data ?? []; const [all, setAll] = useState(false);
  const sections = list.reduce((a, x) => a + (x.provisions ?? 0), 0); const notices = list.reduce((a, x) => a + (x.notices ?? 0), 0);
  const shown = all ? list : list.slice(0, FIRST_PROPOSALS);
  return (
    <Section title="Waiting for approval" desc="Statute changes a source has prepared. A person reads each one; an approved proposal is taken in by the next run.">
      {p.error ? <ErrorBox error={p.error} /> : p.loading && !p.data ? <Skeleton className="h-16" /> : !list.length ? <p className="text-[13.5px] text-ink-3">Nothing is waiting for approval.</p>
        : <>
          <p className="num mb-3 text-[13.5px] text-ink-2">{n(list.length)} {list.length === 1 ? "proposal" : "proposals"}: {n(sections)} sections and {n(notices)} status {notices === 1 ? "notice" : "notices"} in all. Open one to read its sections.</p>
          <ul className="divide-y divide-line rounded-lg border border-line">{shown.map(x => <ProposalRow key={x.name} x={x} admin={admin} onDone={onDone} />)}</ul>
          {list.length > FIRST_PROPOSALS && <Button size="sm" variant="ghost" className="mt-2" onClick={() => setAll(v => !v)}>{all ? "Show fewer" : `Show the other ${n(list.length - FIRST_PROPOSALS)}`}</Button>}
        </>}
    </Section>
  );
}
const FIRST_SECTIONS = 40;
function ProposalRow({ x, admin, onDone }: { x: Proposal; admin: boolean; onDone: () => void }) {
  const [open, setOpen] = useState(false); const [allSecs, setAllSecs] = useState(false); const [by, setBy] = useState(""); const [reason, setReason] = useState(""); const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const notes = Array.isArray(x.notes) ? x.notes : x.notes ? [x.notes] : [];
  async function decide(path: string, body: unknown, msg: string) { setBusy(true); setErr(null); try { await api.admin(path, body); toast(msg); onDone(); } catch (e) { setErr(explain(e)); } finally { setBusy(false); } }
  return (
    <li className="p-4">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <button onClick={() => setOpen(o => !o)} aria-expanded={open} className="flex min-w-0 flex-1 items-baseline gap-1.5 text-left text-[14px] font-medium text-ink hover:text-accent"><ChevronRight className={cn("h-3.5 w-3.5 shrink-0 self-center transition-transform", open && "rotate-90")} aria-hidden />{x.title}</button>
        <span className="num text-[12.5px] text-ink-3">{n(x.provisions)} {x.provisions === 1 ? "provision" : "provisions"} · {n(x.notices)} status {x.notices === 1 ? "notice" : "notices"} · {x.source}{x.prepared ? ` · prepared ${longDate(x.prepared)}` : ""}</span>
      </div>
      {open && <div className="mt-3 space-y-3 pl-5">
        {x.url && <p className="text-[13px]"><a href={x.url} target="_blank" rel="noreferrer" className="link">Official source <ExternalLink className="inline h-3 w-3" aria-hidden /></a></p>}
        {notes.length > 0 && <ul className="list-disc space-y-1 pl-5 text-[13px] text-ink-2">{notes.map((t, i) => <li key={i}>{t}</li>)}</ul>}
        {x.sections.length > 0 && <div className="max-h-60 overflow-auto rounded-md border border-line"><table className="tbl"><thead className="sticky"><tr><th>Section</th><th>Heading</th><th className="text-right">Words</th></tr></thead><tbody>{(allSecs ? x.sections : x.sections.slice(0, FIRST_SECTIONS)).map((s, i) => <tr key={i}><td className="font-mono text-[12px]">{s.section}</td><td>{s.title}</td><td className="num text-right">{n(s.words)}</td></tr>)}</tbody></table></div>}
        {x.sections.length > FIRST_SECTIONS && <Button size="sm" variant="ghost" onClick={() => setAllSecs(v => !v)}>{allSecs ? `Show the first ${FIRST_SECTIONS} sections` : `Show all ${n(x.sections.length)} sections`}</Button>}
        {x.drafted_notices.length > 0 && <div><div className="mb-1 text-[13px] font-medium text-ink">Status notices it would record</div><ul className="space-y-1 text-[13px] text-ink-2">{x.drafted_notices.map((d, i) => <li key={i}>{d.act}: {statusLabel(d.status)}{d.effective_date ? ` from ${longDate(d.effective_date)}` : ""}{d.successor ? `; successor ${d.successor}` : ""}</li>)}</ul></div>}
        {admin ? <div className="flex flex-wrap items-end gap-2">
          <Field label="Approved by" className="w-56"><Input value={by} onChange={e => setBy(e.target.value)} placeholder="Your name" /></Field>
          <Button variant="primary" disabled={busy || !by.trim()} onClick={() => decide("/updates/approve", { name: x.name, by: by.trim() }, `Approved ${x.name}`)}>Approve</Button>
          <Field label="Reason for rejecting" className="w-64"><Input value={reason} onChange={e => setReason(e.target.value)} placeholder="Optional" /></Field>
          <Button variant="danger" disabled={busy} onClick={() => decide("/updates/reject", { name: x.name, reason }, `Rejected ${x.name}`)}>Reject</Button>
        </div> : <div><Caption>To decide, run one of these on the server:</Caption><pre className="mt-1 overflow-x-auto rounded-md border border-line bg-sunken p-2.5 font-mono text-[12px] text-ink-2">{`python -m lawline.updates approve ${x.name} --by "Your name"\npython -m lawline.updates reject ${x.name} --reason "..."`}</pre></div>}
        {err && <ErrorBox error={err} />}
      </div>}
    </li>
  );
}

/* ----------------------------------------------------------------------------- history */
function Runs({ h, onDiff }: { h: Fetched<UpdRun[] | null>; onDiff: (doc: string) => void }) {
  const [sel, setSel] = useState<string | null>(null);
  const runs = h.data ?? []; const cur = runs.find(r => r.run_id === sel) ?? null;
  return (
    <Section title="Run history" desc="Each update run, newest first. Select a run to see its check against the benchmark and the documents it changed." flush>
      {h.error ? <div className="px-5 pb-5"><ErrorBox error={h.error} /></div> : h.loading && !h.data ? <div className="px-5 pb-5"><Skeleton className="h-32" /></div> : !runs.length ? <p className="px-5 pb-5 text-[13.5px] text-ink-3">No update has been run yet. The base corpus is served as it was built.</p> : (<>
        <div className="max-h-[420px] overflow-auto"><table className="tbl">
          <thead className="sticky"><tr><th className="pl-5">Started</th><th>Trigger</th><th>Result</th><th className="text-right">Added</th><th className="text-right">Amended</th><th className="text-right">Notices</th><th>Generation</th><th className="pr-5">Benchmark check</th></tr></thead>
          <tbody>{runs.map(r => { const [label, tone] = runStatus(r.status); const g = r.gate; return (
            <tr key={r.run_id} className={cn(sel === r.run_id && "bg-accent-soft/60")}>
              <td className="whitespace-nowrap pl-5"><button onClick={() => setSel(s => s === r.run_id ? null : r.run_id)} aria-expanded={sel === r.run_id} className="link text-left">{when(r.started)}</button></td>
              <td>{r.trigger}</td>
              <td><Tag tone={tone}>{label}</Tag></td>
              <td className="num text-right">{n(r.counts?.added)}</td><td className="num text-right">{n(r.counts?.amended)}</td><td className="num text-right">{n(r.counts?.notices)}</td>
              <td className="font-mono text-[12px]">{r.generation ?? (r.status === "rolled_back" ? "base" : "–")}</td>
              <td className="pr-5">{!g ? "–" : g.passed === null ? "Skipped" : g.passed ? "Passed" : "Failed"}{g?.change !== undefined && <span className="num ml-1.5 text-ink-3">({g.change >= 0 ? "+" : ""}{g.change.toFixed(3)})</span>}</td>
            </tr>); })}</tbody>
        </table></div>
        {cur && <RunDetail key={cur.run_id} r={cur} onDiff={onDiff} />}
      </>)}
    </Section>
  );
}
function Fact({ k, children }: { k: string; children: ReactNode }) { return <div className="min-w-0"><dt className="text-[12.5px] text-ink-3">{k}</dt><dd className="num mt-0.5 text-[14px] text-ink">{children}</dd></div>; }
function RunDetail({ r, onDiff }: { r: UpdRun; onDiff: (doc: string) => void }) {
  const g = r.gate; const srcs = Object.entries(r.sources ?? {});
  return (
    <div className="space-y-5 border-t border-line px-5 py-5">
      <div><h3 className="text-[14px] font-semibold text-ink">Run {r.run_id}</h3><Caption>Started {when(r.started)}{r.finished ? `, finished ${when(r.finished)}` : ""}. Base corpus {r.base ?? "v2"}{r.parent ? `, built on ${r.parent}` : ""}{r.undone ? `; undid ${r.undone}` : ""}.</Caption></div>
      {g && (g.passed === null ? <Callout tone="info">The benchmark check was skipped for this run{g.reason ? `: ${g.reason}` : ""}.</Callout> : <div>
        <div className="mb-2 flex flex-wrap items-center gap-2"><h4 className="text-[13px] font-semibold text-ink">Benchmark check</h4><Tag tone={g.passed ? "ok" : "bad"}>{g.passed ? "Passed" : "Failed"}</Tag>{g.reason && <span className="text-[13px] text-ink-2">{g.reason}</span>}</div>
        {g.base && g.updated ? <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3 lg:grid-cols-6">
          <Fact k="Base macro Recall@5">{g.base["macro_R@5"].toFixed(3)}</Fact>
          <Fact k="Updated macro Recall@5">{g.updated["macro_R@5"].toFixed(3)}</Fact>
          <Fact k="Change (limit)">{(g.change ?? 0) >= 0 ? "+" : ""}{(g.change ?? 0).toFixed(4)} (−{(g.tolerance ?? 0).toFixed(3)})</Fact>
          <Fact k="Queries lost / gained">{n(g.flipped?.lost)} / {n(g.flipped?.gained)}</Fact>
          <Fact k="New documents found">{g.reachability ? `${n(g.reachability.found)} of ${n(g.reachability.checked)}` : "–"}</Fact>
          <Fact k="Probe questions failed">{g.probes ? `${g.probes.failed.length} of ${g.probes.asked}` : "–"}</Fact>
        </dl> : g.problems?.length ? <ul className="list-disc pl-5 text-[13px] text-ink-2">{g.problems.map((p, i) => <li key={i}>{p}</li>)}</ul> : null}
        {g.base?.queries && <Caption className="mt-2">Measured on {n(g.base.queries)} benchmark queries, on the base corpus and on the updated one, with the serving configuration.{g.benchmark_targets_amended?.length ? ` ${g.benchmark_targets_amended.length} of those queries have an answer that this run reworded.` : ""}</Caption>}
      </div>)}
      {srcs.length > 0 && <div><h4 className="mb-1.5 text-[13px] font-semibold text-ink">Sources in this run</h4><ul className="space-y-1 text-[13px] text-ink-2">{srcs.map(([k, v]) => <li key={k}><span className="font-mono text-[12px] text-ink">{k}</span>: {v.error ? `error: ${v.error}` : v.skipped === "not due" ? "not due" : v.changed === false ? "unchanged" : `${n(v.added)} added, ${n(v.amended)} amended, ${n(v.notices)} notices${v.proposals ? `, ${v.proposals} proposals for approval` : ""}`}{v.detail ? ` (${v.detail})` : ""}</li>)}</ul></div>}
      <Changes r={r} onDiff={onDiff} />
    </div>
  );
}
const PAGE = 25;
function Changes({ r, onDiff }: { r: UpdRun; onDiff: (doc: string) => void }) {
  const [kind, setKindRaw] = useState<"" | "added" | "amended" | "notice">(""); const [off, setOff] = useState(0);
  const setKind = (k: typeof kind) => { setKindRaw(k); setOff(0); };
  const c = useFetch(() => optional(api.get<{ total: number; rows: UpdChange[] }>(`/updates/changes?run_id=${encodeURIComponent(r.run_id)}&kind=${kind}&limit=${PAGE}&offset=${off}`)), [r.run_id, kind, off]);
  const total = (r.counts?.added ?? 0) + (r.counts?.amended ?? 0) + (r.counts?.notices ?? 0);
  if (!total) return null;
  const rows = c.data?.rows ?? []; const shown = c.data?.total ?? 0;
  return (
    <div>
      <h4 className="mb-1 text-[13px] font-semibold text-ink">What changed</h4>
      <Tabs value={kind} onChange={setKind} className="mb-2" items={[{ id: "", label: "All", count: total }, { id: "added", label: "Added", count: r.counts?.added ?? 0 }, { id: "amended", label: "Amended", count: r.counts?.amended ?? 0 }, { id: "notice", label: "Status notices", count: r.counts?.notices ?? 0 }]} />
      {c.error ? <ErrorBox error={c.error} /> : c.loading && !c.data ? <Skeleton className="h-24" /> : !rows.length ? <p className="text-[13.5px] text-ink-3">Nothing of this kind in this run.</p> : (<>
        <div className="overflow-x-auto rounded-md border border-line"><table className="tbl">
          <thead><tr><th>Change</th><th>Document</th><th>In force from</th><th>Source</th></tr></thead>
          <tbody>{rows.map((x, i) => (
            <tr key={(x.doc_id ?? "") + i}>
              <td><Tag tone={x.kind === "amended" ? "info" : x.kind === "notice" ? "warn" : "neutral"}>{x.kind === "notice" ? "Status notice" : x.kind === "amended" ? "Amended" : "Added"}</Tag></td>
              <td className="min-w-[24ch]"><div className="text-ink">{x.citation}</div>{x.title && !x.citation.startsWith(x.title) && <div className="text-[12px] text-ink-3">{x.title}</div>}
                <div className="mt-1 flex flex-wrap gap-3 text-[12.5px]">{x.kind === "amended" && x.doc_id && <button className="link" onClick={() => onDiff(x.doc_id!)}>Compare wording</button>}{x.doc_id && x.doc_type === "statute" && <Link className="link" to={`/app/provisions?doc=${encodeURIComponent(x.doc_id)}`}>Open provision</Link>}</div></td>
              <td className="whitespace-nowrap">{longDate(x.effective_date) || "–"}</td>
              <td>{x.url ? <a href={x.url} target="_blank" rel="noreferrer" className="link">{x.authority || x.source}</a> : x.authority || x.source}</td>
            </tr>))}</tbody>
        </table></div>
        {shown > PAGE && <div className="mt-2 flex items-center gap-2 text-[13px] text-ink-3"><Button size="sm" disabled={off === 0} onClick={() => setOff(o => Math.max(0, o - PAGE))}>Previous</Button><Button size="sm" disabled={off + PAGE >= shown} onClick={() => setOff(o => o + PAGE)}>Next</Button><span className="num">{off + 1}–{Math.min(shown, off + PAGE)} of {n(shown)}</span></div>}
      </>)}
    </div>
  );
}

/* ------------------------------------------------------------------------------ word diff */
type Piece = { t: string; k: "same" | "del" | "ins" };
/** Word-level diff: common head and tail are trimmed first, then a longest-common-subsequence table over what is left.
 *  Above about four million cells the middle is shown as removed then added, which is still correct, only coarser. */
function wordDiff(a: string, b: string): Piece[] {
  const A = a.split(/(\s+)/).filter(Boolean), B = b.split(/(\s+)/).filter(Boolean);
  let s = 0; while (s < A.length && s < B.length && A[s] === B[s]) s++;
  let e = 0; while (e < A.length - s && e < B.length - s && A[A.length - 1 - e] === B[B.length - 1 - e]) e++;
  const a2 = A.slice(s, A.length - e), b2 = B.slice(s, B.length - e); const mid: Piece[] = [];
  if (a2.length * b2.length > 4_000_000) { mid.push(...a2.map(t => ({ t, k: "del" as const })), ...b2.map(t => ({ t, k: "ins" as const }))); }
  else {
    const m = a2.length, k = b2.length; const L = Array.from({ length: m + 1 }, () => new Uint32Array(k + 1));
    for (let i = m - 1; i >= 0; i--) for (let j = k - 1; j >= 0; j--) L[i][j] = a2[i] === b2[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    let i = 0, j = 0;
    while (i < m && j < k) { if (a2[i] === b2[j]) { mid.push({ t: a2[i], k: "same" }); i++; j++; } else if (L[i + 1][j] >= L[i][j + 1]) mid.push({ t: a2[i++], k: "del" }); else mid.push({ t: b2[j++], k: "ins" }); }
    while (i < m) mid.push({ t: a2[i++], k: "del" }); while (j < k) mid.push({ t: b2[j++], k: "ins" });
  }
  const out = [...A.slice(0, s).map(t => ({ t, k: "same" as const })), ...mid, ...A.slice(A.length - e).map(t => ({ t, k: "same" as const }))];
  // join runs of the same kind so the markup stays small
  return out.reduce<Piece[]>((acc, p) => { const last = acc[acc.length - 1]; if (last && last.k === p.k) last.t += p.t; else acc.push({ ...p }); return acc; }, []);
}
function DiffDrawer({ doc, onClose }: { doc: string | null; onClose: () => void }) {
  const d = useFetch(() => doc ? optional(api.get<UpdDiff>(`/updates/diff?doc_id=${encodeURIComponent(doc)}`)) : Promise.resolve(null), [doc]);
  const x = d.data; const prev = x?.previous.length ? x.previous[x.previous.length - 1] : null;
  const pieces = useMemo(() => x?.current && prev ? wordDiff(prev.text, x.current.text) : null, [x, prev]);
  return (
    <Drawer open={!!doc} onClose={onClose} title="Before and after" width={760}>
      {d.error ? <ErrorBox error={d.error} /> : d.loading ? <Skeleton className="h-64" /> : !x ? <Empty title="No earlier wording" desc="No update has reworded this document, so there is nothing to compare." /> : (
        <div className="space-y-4">
          <div><div className="text-[15px] font-semibold text-ink">{x.title}</div>
            <Caption>{x.current ? <>Current wording{x.current.since ? ` in force from ${longDate(x.current.since)}` : ""}{x.current.url && <> · <a className="link" href={x.current.url} target="_blank" rel="noreferrer">{x.current.authority || "source"}</a></>}.</> : "This document is no longer served in an updated form."}{prev ? ` Previous wording ${prev.valid_from ? `from ${longDate(prev.valid_from)} ` : ""}${prev.valid_to ? `to ${longDate(prev.valid_to)}` : ""}.` : ""}</Caption></div>
          {pieces ? <>
            <p className="flex flex-wrap gap-4 text-[12.5px] text-ink-3"><span><del className="bg-bad-soft text-bad">struck through</del> removed</span><span><ins className="bg-ok-soft text-ok no-underline decoration-ok underline">underlined</ins> added</span></p>
            <p className="statute">{pieces.map((p, i) => p.k === "same" ? <span key={i}>{p.t}</span> : p.k === "del" ? <del key={i} className="bg-bad-soft text-bad decoration-bad">{p.t}</del> : <ins key={i} className="bg-ok-soft text-ok underline decoration-ok">{p.t}</ins>)}</p>
          </> : x.current && <p className="statute">{x.current.text}</p>}
          {x.previous.length > 1 && <details><summary className="cursor-pointer text-[13px] text-ink-2">Older wordings ({x.previous.length - 1})</summary><div className="mt-2 space-y-3">{x.previous.slice(0, -1).reverse().map((v, i) => <div key={i} className="rounded-md border border-line p-3"><Caption>{v.valid_from ? longDate(v.valid_from) : "From the base corpus"} to {longDate(v.valid_to) || "–"}</Caption><p className="statute-sm mt-1 whitespace-pre-wrap">{v.text}</p></div>)}</div></details>}
        </div>)}
    </Drawer>
  );
}

/* --------------------------------------------------------------------------- register */
function SourceLinks({ list }: { list: string[] }) {
  return <span className="flex flex-col gap-0.5">{list.slice(0, 3).map((u, i) => u.startsWith("corpus:")
    ? <Link key={i} className="link" to={`/app/provisions?doc=${encodeURIComponent(u.slice(7))}`}>{"Corpus: " + u.slice(7).split("::").slice(1).join(" s.")}</Link>
    : /^https?:/.test(u) ? <a key={i} className="link" href={u} target="_blank" rel="noreferrer">{new URL(u).hostname.replace(/^www\./, "")}</a> : <span key={i}>{u}</span>)}</span>;
}
function Register() {
  const r = useFetch(() => optional(api.get<RegisterRow[]>("/updates/register")));
  const [q, setQ] = useState(""); const [state, setState] = useState("");
  const rows = useMemo(() => r.data ?? [], [r.data]);
  const states = useMemo(() => Array.from(new Set(rows.map(x => x.status))).sort(), [rows]);
  const shown = useMemo(() => { const t = q.trim().toLowerCase(); return rows.filter(x => (!state || x.status === state) && (!t || [x.act, x.section, x.successor, x.note].some(v => v && String(v).toLowerCase().includes(t)))); }, [rows, q, state]);
  return (
    <Section title="Not in force" desc="Acts and provisions the register records as repealed, struck down, in abeyance or not yet in force, each checked against the source linked. Passages from them stay searchable, because older cases still turn on them, and carry this note." flush>
      <div className="flex flex-wrap items-end gap-3 px-5 pb-3">
        <Field label="Search the register" className="min-w-0 flex-1 basis-60"><Input value={q} onChange={e => setQ(e.target.value)} placeholder="Act, section or successor" /></Field>
        <Field label="State" className="w-48"><Select value={state} onChange={e => setState(e.target.value)}><option value="">All</option>{states.map(s => <option key={s} value={s}>{statusLabel(s)}</option>)}</Select></Field>
        {r.data && <Caption className="num pb-2.5">{shown.length} of {rows.length}</Caption>}
      </div>
      {r.error ? <div className="px-5 pb-5"><ErrorBox error={r.error} /></div> : r.loading ? <div className="px-5 pb-5"><Skeleton className="h-40" /></div> : !rows.length ? <p className="px-5 pb-5 text-[13.5px] text-ink-3">The register is empty on this API.</p> : !shown.length ? <p className="px-5 pb-5 text-[13.5px] text-ink-3">Nothing in the register matches.</p> : (
        <div className="max-h-[560px] overflow-auto"><table className="tbl">
          <thead className="sticky"><tr><th className="pl-5">Act or provision</th><th>State</th><th>From</th><th>Successor</th><th className="pr-5">Checked against</th></tr></thead>
          <tbody>{shown.map((x, i) => (
            <tr key={x.act + (x.section ?? "") + i}>
              <td className="min-w-[28ch] pl-5"><div className="font-medium text-ink">{x.section ? `Section ${x.section}, ` : ""}{x.act}</div><div className="mt-0.5 text-[12.5px] text-ink-3">{x.note}</div></td>
              <td><Tag tone="warn">{statusLabel(x.status)}</Tag></td>
              <td className="whitespace-nowrap">{longDate(x.effective_date) || "–"}</td>
              <td className="min-w-[18ch]">{x.successor ?? "–"}</td>
              <td className="pr-5 text-[12.5px]">{x.sources.length ? <SourceLinks list={x.sources} /> : "–"}</td>
            </tr>))}</tbody>
        </table></div>
      )}
    </Section>
  );
}

/* ---------------------------------------------------------------------------- commands */
const CMDS = `python -m lawline.updates status              # what is served, each source, when it is next due
python -m lawline.updates check               # ask each source whether anything changed
python -m lawline.updates run --due           # take in what changed: fetch, index, check, promote
python -m lawline.updates pending             # statute changes waiting for a decision
python -m lawline.updates approve NAME --by "Your name"
python -m lawline.updates history             # past runs
python -m lawline.updates rollback            # serve the previous generation again
python -m lawline.updates cadence monthly --source hf_statutes`;
function Commands() {
  return (
    <Section title="Running updates" desc="On this deployment updates are run from the command line on the server.">
      <pre className="overflow-x-auto rounded-md border border-line bg-sunken p-3 font-mono text-[12px] leading-relaxed text-ink-2">{CMDS}</pre>
      <Caption className="mt-3">To use buttons on this page instead, start the API with LAWLINE_ADMIN_TOKEN set and save the same token under <Link to="/app/settings" className="link">Settings</Link>.</Caption>
    </Section>
  );
}
