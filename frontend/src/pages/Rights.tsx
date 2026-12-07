import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowLeft, Banknote, Briefcase, Car, ChevronRight, FileWarning, Home, MessageSquareText, Search, Shield, ShoppingBag, Siren, Wifi, type LucideIcon } from "lucide-react";
import { api, longDate, type RightsDetail, type RightsItem } from "@/lib/api";
import { useFetch } from "@/lib/hooks";
import { Button, Callout, Card, ErrorBox, H3, Page, PinButton, Progress, Skeleton, StatusLine } from "@/components/ui";
import { cn } from "@/lib/utils";
/** A source line may end in "(Publisher: https://…)": the address becomes a link, the rest stays text. */
const linkify = (x: string) => x.split(/(https?:\/\/[^\s)]+)/).map((part, i) => i % 2 ? <a key={i} href={part} target="_blank" rel="noreferrer" className="link">{new URL(part).hostname.replace(/^www\./, "")}</a> : part);
const ICONS: Record<string, LucideIcon> = { handcuffs: Siren, "file-warning": FileWarning, banknote: Banknote, home: Home, "shopping-bag": ShoppingBag, shield: Shield, car: Car, search: Search, briefcase: Briefcase, wifi: Wifi };

export default function Rights() {
  const [params, setParams] = useSearchParams(); const id = params.get("s");
  const list = useFetch(() => api.get<RightsItem[]>("/rights"));
  const det = useFetch(() => id ? api.get<RightsDetail>(`/rights?scenario=${encodeURIComponent(id)}`) : Promise.resolve(null), [id]);
  const [step, setStep] = useState(0); const [stepFor, setStepFor] = useState(id);
  if (stepFor !== id) { setStepFor(id); setStep(0); }   // another guide, including one reached with Back, starts at step 1
  const d = det.data;
  return (
    <Page title="Rights Guides" desc="What to do in a common situation, in what order, and which provision gives you the right. Each step links to the statute text."
      actions={id && <Button onClick={() => setParams({})}><ArrowLeft className="h-4 w-4" />All guides</Button>}>
      {list.error ? <ErrorBox error={list.error} /> : !id ? (
        !list.data ? <Skeleton className="h-96" /> : (
          <Card flush className="grid overflow-hidden sm:grid-cols-2">
            {list.data.map(r => { const I = ICONS[r.icon] ?? Shield; return (
              <button key={r.id} onClick={() => setParams({ s: r.id })} className="group flex items-start gap-3.5 border-b border-line p-5 text-left transition-colors hover:bg-sunken sm:odd:border-r">
                <I className="mt-0.5 h-5 w-5 shrink-0 text-ink-3 group-hover:text-accent" aria-hidden />
                <span className="min-w-0 flex-1"><span className="block text-[15px] font-medium text-ink group-hover:text-accent">{r.title}</span><span className="mt-0.5 block text-[13.5px] text-ink-3">{r.summary}</span></span>
                <span className="num flex shrink-0 items-center gap-1 text-[12.5px] text-ink-3" title={r.checked ? `Checked ${longDate(r.checked)}` : undefined}>{r.steps} steps<ChevronRight className="h-3.5 w-3.5" aria-hidden /></span>
              </button>); })}
          </Card>)
      ) : null}
      {!id && list.data && list.data.some(r => r.checked) && <p className="-mt-2 text-[12.5px] text-ink-3">Guides checked {longDate(list.data.map(r => r.checked ?? "").sort().reverse()[0])} against the statute text and official or court sources. They are general information, not advice on your case.</p>}
      {list.error || !id ? null : det.error ? <ErrorBox error={det.error} /> : det.loading || !d ? <Skeleton className="h-96" /> : (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
          <Card flush>
            <div className="border-b border-line p-5">
              <h2 className="font-serif text-[22px] font-medium text-ink">{d.title}</h2><p className="mt-1 text-[14px] text-ink-2">{d.summary}</p>
              {d.checked && <p className="mt-1 text-[12.5px] text-ink-3">Checked {longDate(d.checked)} against the sources listed below the steps.</p>}
              {d.applies && <p className="mt-2 text-[13.5px] text-ink-2"><span className="font-medium text-ink">Which law applies.</span> {d.applies}</p>}
              <div className="mt-4 flex items-center gap-3"><Progress value={(step + 1) / d.steps.length} className="flex-1" /><span className="num shrink-0 text-[12.5px] text-ink-3">Step {step + 1} of {d.steps.length}</span></div>
            </div>
            <ol className="p-5">
              {d.steps.map((s, i) => (
                <li key={i} className="relative flex gap-4 pb-5 last:pb-0">
                  {i < d.steps.length - 1 && <span className="absolute left-[13px] top-7 h-[calc(100%-28px)] w-px bg-line" aria-hidden />}
                  <button onClick={() => setStep(i)} aria-label={`Go to step ${i + 1}`} aria-current={i === step ? "step" : undefined} className={cn("num relative flex h-[27px] w-[27px] shrink-0 items-center justify-center rounded-full border text-[12px] font-medium transition-colors", i <= step ? "border-ink bg-ink text-white" : "border-line-strong bg-surface text-ink-3 hover:border-ink-3")}>{i + 1}</button>
                  <p onClick={() => setStep(i)} className={cn("cursor-pointer pt-0.5 text-[15px] leading-relaxed", i > step ? "text-ink-3" : "text-ink")}>{s}</p>
                </li>))}
            </ol>
            {(d.corpus_note || (d.sources?.length ?? 0) > 0) && <div className="space-y-3 border-t border-line p-5">
              {d.corpus_note && <Callout tone="warn" title="The corpus copy is out of date">{d.corpus_note}</Callout>}
              {d.sources && d.sources.length > 0 && <div><H3 className="mb-1.5">Sources</H3><ul className="list-disc space-y-1 pl-5 text-[13px] text-ink-2">{d.sources.map((x, i) => <li key={i} className="break-words">{linkify(x)}</li>)}</ul></div>}
            </div>}
            <div className="flex flex-wrap items-center gap-2 border-t border-line p-4">
              <Button variant="primary" onClick={() => setStep(s => Math.min(d.steps.length - 1, s + 1))} disabled={step >= d.steps.length - 1}>Next step</Button>
              <Link to={`/app/counsel?q=${encodeURIComponent(d.title + " — what are my options and rights in detail?")}`}><Button><MessageSquareText className="h-4 w-4" />Ask Counsel about this</Button></Link>
              <span className="ml-auto"><PinButton labelled kind="note" title={d.title} body={d.steps.map((s, i) => `${i + 1}. ${s}`).join("\n")} meta={{ to: `/app/rights?s=${encodeURIComponent(id)}` }} /></span>
            </div>
          </Card>
          <aside>
            <H3 className="mb-3">Provisions behind the steps</H3>
            <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
              {d.provisions.map((p, i) => (
                <li key={i} className="p-4">
                  <div className="text-[14px] font-semibold text-ink">{p.act.startsWith("Constitution") ? "Article" : "Section"} {p.section}</div>
                  <div className="text-[12.5px] text-ink-3">{p.act}{p.title ? ` · ${p.title.split(" — ")[0]}` : ""}</div>
                  {p.status && <StatusLine status={p.status} className="mt-2" />}
                  {p.number_check?.ok === false && p.number_check.text_number && <p className="mt-1.5 text-[12.5px] text-warn">Stored as section {p.section}; the text is section {p.number_check.text_number}.</p>}
                  {p.in_corpus === false && <p className="mt-1.5 text-[12.5px] text-ink-3">Not in LawLine's corpus.</p>}
                  {p.text && <p className="statute-sm mt-2 line-clamp-3">{p.text.replace(/^.*?—\s*Section \S+\.\s*/, "")}</p>}
                  {p.doc_id && <Link to={`/app/provisions?doc=${encodeURIComponent(p.doc_id)}`} className="link mt-2 inline-block text-[13px]">Read the full text</Link>}
                </li>))}
            </ul>
          </aside>
        </div>
      )}
    </Page>
  );
}
