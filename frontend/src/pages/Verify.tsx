import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ShieldAlert, ShieldCheck, ShieldQuestion, ShieldX } from "lucide-react";
import { api, statusLabel, type VerifyOut } from "@/lib/api";
import { Button, Caption, Card, Empty, ErrorBox, Field, Page, Progress, Section, Skeleton, Stat, Textarea, Workbench } from "@/components/ui";
import { cn } from "@/lib/utils";

const SAMPLE = `The accused is charged under Section 420 IPC and Section 120B of the Indian Penal Code, read with Section 66D of the Information Technology Act, 2000. The complainant also invokes Article 21 of the Constitution and Section 138 of the Negotiable Instruments Act, 1881. Counsel cited Section 999 BNS and Section 482 CrPC for quashing.`;

// The API (lawline/api_features.py check_citation) gives each citation a verdict and a message. An older server sends
// neither, so the verdict falls back to found / status / number_check.
type Cite = VerifyOut["citations"][number];
type Verdict = NonNullable<Cite["verdict"]>;
const GONE = new Set(["repealed", "superseded", "struck_down", "in_abeyance"]);
const verdict = (c: Cite): Verdict => c.verdict ?? (!c.found ? (c.act_guess ? "not_found" : "act_not_recognised") : c.number_check?.ok === false ? "number_unverified" : c.status && GONE.has(c.status.state) ? "not_in_force" : "exists");
type Kind = "ok" | "warn" | "bad" | "unchecked";
/** found and in force; found with a reason to look again; wrong; outside what the corpus can check. */
const KIND: Record<Verdict, Kind> = { exists: "ok", not_in_force: "warn", number_unverified: "warn", act_incomplete: "unchecked", schedule_article: "unchecked", order_rule: "unchecked", not_found: "bad", act_not_recognised: "bad" };
const LABEL: Record<Verdict, string> = { exists: "Found", not_in_force: "Found, not in force", number_unverified: "Found, number unverified", act_incomplete: "Not checked: Act only partly in the corpus", schedule_article: "Not checked: Schedule article", order_rule: "Not checked: CPC Order and Rule", not_found: "Not found", act_not_recognised: "Act not recognised" };
const FALLBACK: Record<Verdict, string> = { exists: "The provision exists in the corpus. Only its existence is checked, not what your text says about it.", not_in_force: "The provision exists but is not in force today.", number_unverified: "A provision is stored under this number, but its text carries a different section number.", act_incomplete: "This section is not in the corpus, but the corpus holds only part of this Act.", schedule_article: "Schedules are not in the corpus, so it could not be checked.", order_rule: "Orders and rules of the CPC are not in the corpus, so this could not be checked.", not_found: "No such section in this Act in the corpus. Check the section number and the Act.", act_not_recognised: "The Act could not be identified. Name it in full, for example “Section 13B of the Hindu Marriage Act, 1955”." };
const RANK: Record<Kind, number> = { ok: 0, unchecked: 1, warn: 2, bad: 3 };
const MARK: Record<Kind, string> = { ok: "bg-ok-soft", unchecked: "bg-sunken underline decoration-line-strong decoration-dotted underline-offset-4", warn: "bg-warn-soft underline decoration-warn decoration-dotted underline-offset-4", bad: "bg-bad-soft underline decoration-bad decoration-wavy underline-offset-4" };
const ICON: Record<Kind, typeof ShieldCheck> = { ok: ShieldCheck, warn: ShieldAlert, unchecked: ShieldQuestion, bad: ShieldX };
const TONE: Record<Kind, string> = { ok: "text-ok", warn: "text-warn", unchecked: "text-ink-3", bad: "text-bad" };
/** The message without the status note the API appends to it: the note gets its own line. */
const message = (c: Cite) => { const m = c.message ?? FALLBACK[verdict(c)]; return c.status?.note && m.endsWith(c.status.note) ? m.slice(0, -c.status.note.length).trim() : m; };
const worst = (cs: Cite[]) => cs.map(c => KIND[verdict(c)]).sort((a, b) => RANK[b] - RANK[a])[0];

export default function Verify() {
  const [text, setText] = useState(""); const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null); const [out, setOut] = useState<VerifyOut | null>(null); const [checked, setChecked] = useState("");
  async function run(t = text) { if (t.trim().length < 3) return; setBusy(true); setErr(null); try { setOut(await api.post<VerifyOut>("/verify", { text: t })); setChecked(t); } catch (e) { setErr(String(e)); } finally { setBusy(false); } }
  const cites = (out?.citations ?? []) as Cite[];
  // "Sections 302 and 307 IPC" gives two citations with the same span: they share one mark. Marks the text that was
  // checked, not what the box holds after later edits.
  const marked = useMemo(() => { if (!out) return null; let i = 0; const parts: { t: string; cs?: Cite[] }[] = []; const src = checked;
    out.citations.forEach(c => { const last = parts[parts.length - 1]; if (last?.cs && last.t === c.span) { last.cs.push(c); return; } const at = src.indexOf(c.span, i); if (at < 0) return; parts.push({ t: src.slice(i, at) }); parts.push({ t: c.span, cs: [c] }); i = at + c.span.length; });
    parts.push({ t: src.slice(i) }); return parts; }, [out, checked]);
  const found = out ? out.found ?? cites.filter(c => c.found).length : 0;
  const count = (k: Kind) => cites.filter(c => KIND[verdict(c)] === k).length;
  const [nOk, nWarn, nBad, nUnchecked] = (["ok", "warn", "bad", "unchecked"] as Kind[]).map(count);
  const share = out?.total ? nOk / out.total : 0;
  return (
    <Page title="Citation Verifier" desc="Paste a draft, a memo or a machine-written answer. Each “Section X of Y” is looked up in the corpus, so a section number that does not exist there is caught, and a provision that is no longer in force is flagged. It checks that the provision exists, not that it says what your text claims.">
      <Workbench input={
        <Card className="space-y-4">
          <Field label="Text to check"><Textarea rows={12} value={text} onChange={e => setText(e.target.value)} placeholder="Paste text with statutory citations…" /></Field>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" onClick={() => void run()} disabled={busy || text.trim().length < 3}><ShieldCheck className="h-4 w-4" aria-hidden />{busy ? "Checking…" : "Verify citations"}</Button>
            <Button variant="ghost" disabled={busy} onClick={() => { setText(SAMPLE); void run(SAMPLE); }}>Try a sample</Button>
          </div>
        </Card>}>
        {err && <ErrorBox error={err} retry={() => void run()} />}
        {busy && <><Skeleton className="h-[112px]" /><Skeleton className="h-56" /></>}
        {!busy && !out && !err && <Empty icon={<ShieldCheck className="h-7 w-7" />} title="The verification report will appear here" desc="A count of the citations found in the corpus, your text with each citation marked, and a line for every citation." />}
        {!busy && out && (<>
          <Card flush>
            <Stat label="Citations found" value={`${found} of ${out.total}`} sub={[`${nOk} found and in force`, nWarn && `${nWarn} to read again (not in force or number unverified)`, nBad && `${nBad} not found`, nUnchecked && `${nUnchecked} the corpus cannot check`].filter(Boolean).join(" · ")} />
            <div className="px-5 pb-5"><Progress value={share} tone={nOk === out.total ? "ok" : nBad ? "bad" : "warn"} />{out.note && <Caption className="mt-3">{out.note}</Caption>}</div>
          </Card>
          {marked && (
            <Section title="Your text, marked" desc="Green: found and in force. Amber, dotted: found but not in force or its number is unverified. Grey, dotted: outside what the corpus holds. Red, wavy: not found.">
              <p className="whitespace-pre-wrap text-[15px] leading-[1.8] text-ink">{marked.map((p, i) => p.cs ? <mark key={i} title={p.cs.map(c => `${c.section}: ${LABEL[verdict(c)]}`).join("; ")} className={cn("rounded px-1 py-0.5 text-ink", MARK[worst(p.cs)])}>{p.t}</mark> : <span key={i}>{p.t}</span>)}</p>
            </Section>)}
          <Section title="Each citation" flush>
            <ul className="divide-y divide-line border-t border-line">
              {cites.map((c, i) => { const v = verdict(c); const k = KIND[v]; const Icon = ICON[k]; const shared = cites.filter(x => x.span === c.span).length > 1; return (
                <li key={i} className="flex items-start gap-3 px-5 py-3">
                  <Icon className={cn("mt-0.5 h-4 w-4 shrink-0", TONE[k])} aria-hidden />
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-baseline gap-x-2"><span className="text-[14px] font-medium text-ink">{shared ? `${/^art/i.test(c.span) ? "Article" : "Section"} ${c.section}` : c.span}</span><span className="text-[12.5px] text-ink-3">{LABEL[v]} · {c.act_guess ?? "Act not recognised"}</span></div>
                    {shared && <p className="text-[12.5px] text-ink-3">From “{c.span}”</p>}
                    <p className="text-[13px] text-ink-2">{message(c)}</p>
                    {c.status?.note && <p className="text-[13px] text-ink-2"><span className="font-medium text-ink">{statusLabel(c.status.state)}.</span> {c.status.note}</p>}
                    {c.number_check?.ok === false && <p className="text-[13px] text-ink-2">{c.number_check.text_number ? `The stored text is headed section ${c.number_check.text_number}. Read it before citing.` : "This Act's copy in the corpus is not reliably numbered, so the number cannot be confirmed."}</p>}
                    {c.found && c.doc_id && <Link to={`/app/provisions?doc=${encodeURIComponent(c.doc_id)}`} className="link text-[13px]">{c.title?.split(" — ")[0].slice(0, 70) || "Open the provision"}</Link>}
                  </div>
                </li>); })}
              {!out.citations.length && <li className="px-5 py-4 text-[14px] text-ink-3">No statutory citations were found in this text. The verifier reads forms such as “Section 420 of the Indian Penal Code” and “s. 438 CrPC”.</li>}
            </ul>
          </Section>
        </>)}
      </Workbench>
    </Page>
  );
}
