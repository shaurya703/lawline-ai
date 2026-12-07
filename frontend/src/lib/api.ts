import { apiState, settings } from "./store";
const ENV_BASE = (import.meta.env.VITE_API_BASE as string | undefined) || "/api";
// "https://host/" is the usual pasted form; "https://host//health" would not answer.
const clean = (b: string) => b.trim().replace(/\/+$/, "");
export const LOCAL_API = "http://localhost:8000";
/** Whether the page itself is served from this machine. Only then is a local backend looked for unasked: from a public
 *  origin the browser would ask every visitor for access to their local network, so there it is the visitor's choice. */
export const servedLocally = import.meta.env.DEV || /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
/** Candidate API bases in priority order: user override → build-time URL → a backend on this machine. */
const candidates = () => Array.from(new Set([clean(settings.get().apiBase), clean(ENV_BASE), ...(servedLocally ? [LOCAL_API, "http://127.0.0.1:8000"] : [])].filter(Boolean)));
async function ping(b: string, ms = 4000) { const t = performance.now(); const c = new AbortController(); const id = setTimeout(() => c.abort(), ms); try { const r = await fetch(b + "/health", { cache: "no-store", signal: c.signal }); return r.ok ? performance.now() - t : null; } catch { return null; } finally { clearTimeout(id); } }
let resolving: Promise<string> | null = null;
/** Pick the first reachable base; remembered until a request fails. */
export function resolveBase(force = false): Promise<string> {
  if (!force && apiState.get().base && apiState.get().ok) return Promise.resolve(apiState.get().base);
  if (resolving) return resolving;
  resolving = (async () => {
    for (const b of candidates()) { const ms = await ping(b, 8000); if (ms !== null) { apiState.set({ base: b, ok: true, ms, checked: Date.now() }); return b; } }
    // nothing answered quickly — the hosted backend may be cold-starting (scale-to-zero); give it one long try
    const primary = candidates()[0];
    const ms = await ping(primary, 60000);
    apiState.set({ base: primary, ok: ms !== null, ms: ms ?? 0, checked: Date.now() });
    return primary;
  })().finally(() => { resolving = null; });
  return resolving;
}
const REQ_TIMEOUT_MS = 180_000;   // must stay above the slowest LLM endpoint
/** String(e) is the message alone, so pages that do setErr(String(e)) show no "Error: " prefix. */
export class ApiError extends Error { status?: number; body?: unknown; constructor(m: string, status?: number, body?: unknown) { super(m); this.status = status; this.body = body; } toString() { return this.message; } }
type Detail = { loc?: unknown[]; msg?: string };
async function fail(r: Response): Promise<never> {
  const raw = await r.text().catch(() => "");
  let detail = /^\s*</.test(raw) ? "" : raw.slice(0, 200);   // never show a proxy's HTML error page
  let body: unknown;      // kept for pages that read more than the message (the Drafting Studio's 503 carries the passages)
  try {
    body = JSON.parse(raw);
    const d = (body as { detail?: unknown }).detail;
    if (typeof d === "string") detail = d;
    else if (Array.isArray(d)) detail = (d as Detail[]).map(x => [(x.loc ?? []).slice(1).join("."), x.msg].filter(Boolean).join(": ")).join("; ");
  } catch { /* not JSON */ }
  throw new ApiError(detail ? `${detail} (HTTP ${r.status})` : `HTTP ${r.status} ${r.statusText}`.trim(), r.status, body);
}
async function req<T>(path: string, init: RequestInit = {}, admin = false): Promise<T> {
  const b = await resolveBase();
  let r: Response;
  // Only a JSON body gets a content type: on a body-less GET it would force a CORS preflight, and FormData sets its own boundary.
  // The admin token goes in a header on the update routes that ask for it, never in the URL, so it stays out of logs and history.
  const headers: Record<string, string> = typeof init.body === "string" ? { "content-type": "application/json" } : {};
  const token = settings.get().adminToken?.trim();
  if (admin && token) headers["x-admin-token"] = token;
  try { r = await fetch(b + path, { ...init, headers: Object.keys(headers).length ? headers : undefined, signal: AbortSignal.timeout(REQ_TIMEOUT_MS) }); }
  catch (e) {
    if (e instanceof DOMException && e.name === "TimeoutError") throw new ApiError(`No answer from the API within ${REQ_TIMEOUT_MS / 1000} seconds`);
    apiState.set({ ok: false }); throw new ApiError(`API unreachable at ${b}`);
  }
  if (!r.ok) return fail(r);
  try { return await r.json() as T; } catch { throw new ApiError("The API returned a response that is not JSON"); }
}
export const api = {
  get: <T,>(p: string) => req<T>(p),
  post: <T,>(p: string, body: unknown) => req<T>(p, { method: "POST", body: JSON.stringify(body) }),
  /** A state-changing update route: sends the admin token saved in Settings. */
  admin: <T,>(p: string, body: unknown = {}) => req<T>(p, { method: "POST", body: JSON.stringify(body) }, true),
  upload: <T,>(p: string, file: File, params = "") => { const fd = new FormData(); fd.append("file", file); return req<T>(p + params, { method: "POST", body: fd }); },
  health: async () => {
    const cur = apiState.get();
    if (!cur.ok) await resolveBase(true);   // one full probe; it records ok, ms and checked itself
    else { const ms = await ping(cur.base); if (ms === null) await resolveBase(true); else apiState.set({ ok: true, ms, checked: Date.now() }); }
    const st = apiState.get(); return { ok: st.ok, ms: st.ms, base: st.base };
  },
};
/** Set when the provision a passage comes from is not in force (lawline/updates/status.py, passage_meta). */
export type PassageStatus = { state: string; date?: string | null; successor?: string | null; note: string };
/** Set when a passage arrived or was reworded through a corpus update. */
export type PassageUpdate = { kind?: string | null; date?: string | null; effective_date?: string | null };
export type Passage = { rank: number; citation: string; text: string; sources: string[]; score: number; doc_id?: string; used?: boolean; status?: PassageStatus | null; updated?: PassageUpdate | null };
/** degraded: the language model could not be reached and the passages are returned alone. general_note: part of the answer
 *  is general background rather than the retrieved text. coverage: how well the retrieved passages cover the question. */
export type ChatOut = { answer: string; translated?: string | null; search_query: string; followups: string[]; passages: Passage[]; timings_ms: Record<string, number>; model?: string;
  degraded?: { reason?: string } | null; general_note?: boolean; coverage?: "none" | "weak" | "ok" | null };
type KgCounts = { nodes: Record<string, number>; edges: Record<string, number> };
/** What updates added on top of the base corpus; `serving` counts the corpus actually being searched. */
export type UpdatesSummary = { generation: string; updated_at: string | null; added: number; amended: number; serving?: { documents: number; chunks: number; kg?: KgCounts } | null };
export type Stats = { corpus: Record<string, number>; gold: Record<string, { queries: number; train_pairs: number }>; kg: KgCounts; answer_eval: (Record<string, Record<string, number>> & { corpus?: string }) | null; chunks: number; corpus_version?: string; updates?: UpdatesSummary | null };
export type Health = { status: string; version?: string; ready?: boolean; index?: string; encoder?: string; updates?: string | null; llm?: string[] | null };

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
/** "2024-07-01" or an ISO timestamp -> "1 July 2024". Read from the string, not a Date, so no time zone can move the day. */
export function longDate(iso?: string | null): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]} ${m[1]}` : "";
}
/** The words for each state in lawline/updates/status.py NOT_IN_FORCE. */
export const STATUS_LABEL: Record<string, string> = { repealed: "Repealed", partly_repealed: "Partly repealed", superseded: "Superseded", struck_down: "Struck down", read_down: "Read down", in_abeyance: "In abeyance", not_yet_in_force: "Not yet in force", partly_in_force: "Partly in force", outdated_text: "Older wording" };
export const statusLabel = (state: string) => STATUS_LABEL[state] ?? state.replace(/_/g, " ").replace(/^./, c => c.toUpperCase());

// ------------------------------------------------------------------ law updates (lawline/api_updates.py)
export type UpdSource = { name: string; label: string; kind: string; url: string; licence?: string; cadence: string; snapshot?: string; approval?: boolean;
  last_checked: string | null; last_changed?: string | null; next_due: string | null; pending: boolean; backlog?: number; error: string | null; upstream?: string };
export type UpdStatus = { enabled: boolean; base_version: string; generation: string | null; counts: Record<string, number> | null; live: { documents?: number; chunks?: number } | null;
  updated_at: string | null; sources: UpdSource[]; last_run: UpdRun | null; cadences: string[]; job: { pid?: number; what?: string; started?: string; log?: string } | null;
  notices?: number; pending?: number; not_in_force?: number; serving: { generation: string | null; chunks: number } | null; admin?: boolean; auto?: boolean };
export type GateSide = { tasks?: Record<string, number>; "macro_R@5": number; queries?: number };
export type Gate = { passed: boolean | null; reason?: string; tolerance?: number; problems?: string[]; base?: GateSide; updated?: GateSide; change?: number;
  flipped?: { lost: number; gained: number; lost_queries?: string[]; gained_queries?: string[] }; benchmark_targets_amended?: string[];
  reachability?: { checked: number; found: number; share: number; missed?: unknown[] }; probes?: { asked: number; failed: unknown[] } };
export type UpdRun = { run_id: string; trigger: string; started: string; finished?: string; status: string; base?: string; generation?: string | null; parent?: string | null; undone?: string;
  counts?: { added: number; amended: number; notices: number }; gate?: Gate; sources?: Record<string, { changed?: boolean; error?: string; detail?: string; added?: number; amended?: number; notices?: number; proposals?: number; skipped?: unknown; notes?: unknown }>;
  proposals?: { name: string; title: string; source: string; url?: string; provisions: number; notices: number }[] };
export type UpdChange = { doc_id: string | null; kind: "added" | "amended" | "notice"; doc_type: string; title: string; citation: string; source: string; date: string | null; effective_date: string | null; authority?: string | null; url?: string | null };
export type UpdDiff = { doc_id: string; title: string; current: { text: string; since: string | null; kind: string | null; authority?: string | null; url?: string | null } | null;
  previous: { text: string; valid_from: string | null; valid_to: string | null; superseded_by: string | null }[] };
export type RegisterRow = { act: string; section: string | null; status: string; effective_date: string | null; successor: string | null; note: string; sources: string[] };
export type Proposal = { name: string; title: string; source: string; url?: string | null; prepared?: string; run_id?: string; notes?: string[] | string; provisions: number; notices: number;
  sections: { section: string; title: string; words: number }[]; drafted_notices: { act: string; status: string; effective_date?: string | null; successor?: string | null; authority?: string | null }[] };
export type Row = Record<string, string | number | null>;
/** ", v1 corpus" when the answer-quality figures were measured on an older corpus than the one being served. */
export const measuredOn = (s: Stats | null | undefined) => s?.answer_eval?.corpus && s.corpus_version && s.answer_eval.corpus !== s.corpus_version ? `, ${s.answer_eval.corpus} corpus` : "";
/** One quiet sentence on what is served on top of the base corpus, e.g. "Plus 582 judgments added by updates to
 *  6 December 2026: 54,328 documents served." The kind is read from the graph: new case nodes are judgments, new
 *  section nodes are provisions. Null when no update has been taken in. */
export function servedLine(s: Stats | null | undefined): string | null {
  const u = s?.updates; if (!u || !(u.added || u.amended)) return null;
  const grew = (k: string) => (u.serving?.kg?.nodes?.[k] ?? 0) - (s!.kg.nodes[k] ?? 0);
  const what = grew("case") === u.added ? (u.added === 1 ? "judgment" : "judgments") : grew("section") === u.added ? (u.added === 1 ? "provision" : "provisions") : (u.added === 1 ? "document" : "documents");
  const parts = [u.added ? `${u.added.toLocaleString()} ${what} added` : "", u.amended ? `${u.amended.toLocaleString()} amended` : ""].filter(Boolean).join(" and ");
  return `Plus ${parts} by updates${u.updated_at ? ` to ${longDate(u.updated_at)}` : ""}${u.serving?.documents ? `: ${u.serving.documents.toLocaleString()} documents served` : ""}.`;
}
export type CorpusVersion = { ablation_ft: Row[]; landmark: Record<string, number | string> | null; corpus: Record<string, number> | null };
export type Analytics = { corpus_version: string; measured_on: Record<string, string>; corpus_versions: { v1: CorpusVersion; v2: CorpusVersion; v2_right_type: Row[] } | null; ablation_base: Row[]; ablation_ft: Row[]; ablation_ft_legalce: Row[]; chunk_sweep: Row[]; latency: Record<string, { mean_ms: number; p50_ms: number; p95_ms: number }> | null; answer_eval: Record<string, Record<string, number>> | null; grounded: Row[]; train_biencoder: { loss_history: { step: number; loss: number }[] } | null; train_reranker: { loss_history: { step: number; loss: number }[] } | null };
export type Prov = { act: string; section: string; title: string; doc_id: string; text: string };
/** coverage: per old code, how many of its numbered sections the curated table maps, plus a note on what the table is. */
export type TransitionCoverage = Record<string, { mapped_sections: number; numbered_sections: number; sections_in_corpus: number | null; successor: string }> & { note?: string };
export type Transition = { old: (Prov & { status?: PassageStatus | null }) | null; new: (Prov & { status?: PassageStatus | null })[]; concepts: string[]; diff: { summary: string; changes: string[]; unchanged: string[]; severity_old: string; severity_new: string } | null;
  mapping?: "curated" | "no_counterpart" | "not_curated"; note?: string | null; coverage?: TransitionCoverage };
export type MapRow = { old_act: string; old_section: string; new_act: string; new_sections: string[]; concepts: string[]; curated?: string; note?: string };
export type Summary = { summary: { title: string; court: string | null; year: number | null; parties: string; facts: string[]; issues: string[]; holding: string; ratio: string; provisions: string[]; precedents: string[]; outcome: string; one_liner: string; key_quotes: string[] }; passages: Passage[]; words: number; quotes_dropped?: number };
export type TimelineOut = { events: { date: string | null; label: string; detail: string; actors: string[]; kind: string; legal_significance: string }[]; gaps: string[]; limitation_flags: string[]; limitation_note?: string };
export type Argument = { point: string; basis: string; citations: number[]; strength: number };
export type ArgueOut = { issues: string[]; side_a: { name: string; arguments: Argument[] }; side_b: { name: string; arguments: Argument[] }; pivotal_facts: string[]; likely_outcome: string; confidence?: number; questions_bench_may_ask: string[]; passages: Passage[];
  /** citations_removed: passage numbers the model gave that matched no retrieved passage and were taken out by the server. */
  outcome_note?: string; citations_removed?: number };
export type Offence = Prov & { status?: PassageStatus | null; successor_sections?: { act: string; section: string }[]; concept: string | null; punishment: { mentions: string[]; max_years: number | null; life: boolean; death: boolean; fine: boolean; severity: number }; classification: { cognizable: boolean | null; bailable: boolean | null; compoundable: boolean | null; triable_by: string; ingredients: string[] } | null };
export type CompareOut = { docs: { doc_id: string; citation: string; act: string; section: string; title: string; text: string }[]; analysis: { overview: string; matrix: { dimension: string; values: string[] }[]; when_to_use: string[]; interplay: string } };
export type Simplified = { plain: string; example: string; key_terms: { term: string; meaning: string }[]; do_dont: string[] };
export type Gloss = { term: string; meaning: string; provisions: { act: string; section: string }[] };
/** checked: the date each guide was last checked against its sources. */
export type RightsItem = { id: string; title: string; icon: string; summary: string; steps: number; checked?: string };
export type RightsDetail = { id: string; title: string; icon: string; summary: string; steps: string[]; checked?: string; sources?: string[]; applies?: string | null; corpus_note?: string | null;
  provisions: { act: string; section: string; title: string | null; doc_id: string | null; text: string | null; in_corpus?: boolean; status?: PassageStatus | null; number_check?: { ok: boolean; text_number?: string | null } | null }[] };
/** period: "3 years", "1 month"; days: the exact count from the start date to the deadline (nominal length without a start date). */
export type LimRow = { id: string; matter: string; days: number; from: string; basis: string; period?: string | null; note?: string; deadline?: string; days_left?: number; assumed_notice_received?: string | null };
export type QuizQ = { id: string; question: string; options: string[] };
export type QuizCheck = { correct: boolean; answer: number; explanation?: string; passages?: Passage[] };
export type CiteVerdict = "exists" | "not_in_force" | "number_unverified" | "act_not_recognised" | "act_incomplete" | "not_found" | "schedule_article" | "order_rule";
/** verified counts only "exists"; found counts every citation located in the corpus; flagged: not in force or number unverified. */
export type VerifyOut = { citations: { span: string; section: string; act_guess: string | null; found: boolean; doc_id: string | null; title: string | null;
  status?: PassageStatus | null; number_check?: { ok: boolean; text_number?: string | null; reason?: string } | null; verdict?: CiteVerdict | null; message?: string | null }[];
  verified: number; total: number; found?: number; flagged?: number; note?: string };
