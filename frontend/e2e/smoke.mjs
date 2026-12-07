// End-to-end smoke test: drives every module of the React app in a real browser against a running API.
//
//   npm run e2e                 every check that does not call the language model
//   npm run e2e -- --llm        also the model-backed flows (spends LLM quota: about 15 calls)
//   npm run e2e -- --only=prov  only checks whose name contains "prov"
//
// Needs the API on :8000 and the dev server on :5173 (or set E2E_BASE). Uses the Chrome already installed.
// A check fails on a wrong result, an uncaught page error, a console error or an API response of 400 or above.
import { chromium } from "playwright-core";
import { readFileSync } from "node:fs";

const BASE = process.env.E2E_BASE || "http://localhost:5173";
const LLM = process.argv.includes("--llm");
const ONLY = (process.argv.find(a => a.startsWith("--only=")) || "").slice(7).toLowerCase();
const HEADED = process.argv.includes("--headed");

const browser = await chromium.launch({ channel: "chrome", headless: !HEADED });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await ctx.newPage();
const problems = [];
page.on("pageerror", e => problems.push("page error: " + String(e).slice(0, 200)));
page.on("console", m => { if (m.type() === "error" && !/Failed to load resource|net::ERR_ABORTED/.test(m.text())) problems.push("console: " + m.text().slice(0, 200)); });
page.on("response", r => { const u = r.url(); if (u.includes("/api/") && r.status() >= 400) problems.push(`HTTP ${r.status()} ${u.slice(u.indexOf("/api/") + 4, u.indexOf("/api/") + 80)}`); });

const main = () => page.locator("main").innerText();
const go = async (route, ms = 700) => { await page.goto(BASE + route); await page.waitForTimeout(ms); };
/** Open a route and wait for the API call it makes on load (registered first, so a fast response is not missed). */
const goFor = async (route, frag, ms = 700) => { const p = api(frag, 30000); await page.goto(BASE + route); const r = await p; await page.waitForTimeout(ms); return r; };
const api = (frag, ms = 120000) => page.waitForResponse(r => r.url().includes("/api/" + frag) && r.request().method() !== "OPTIONS", { timeout: ms });
const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
const expect = (cond, msg) => { if (!cond) throw new Error(msg); };
const json = async path => (await fetch(BASE + "/api" + path)).json();
const n = v => Number(v).toLocaleString("en-US");

const checks = [];
const check = (name, fn, opts = {}) => checks.push({ name, fn, ...opts });

// ---------------------------------------------------------------------------------------------- landing and overview
// The landing page shows the frozen base-corpus figures (facts.json). They equal the live /stats only while no update
// has been taken in; after one, /stats counts the updated corpus and the landing page must still show the base.
const FACTS = JSON.parse(readFileSync(new URL("../src/lib/facts.json", import.meta.url), "utf8"));
check("landing: figures match the base corpus and results", async () => {
  const [stats, an] = await Promise.all([json("/stats"), json("/analytics")]);
  const routed = an.ablation_ft.find(r => String(r.config).startsWith("routed") && r.task === "macro");
  const base = { statutes: FACTS.corpus.provisions, cases: FACTS.corpus.judgments };
  if (!stats.updates) for (const k of ["statutes", "cases"]) expect(stats.corpus[k] === base[k], `facts.json says ${base[k]} ${k}, the API serves ${stats.corpus[k]} with no update taken in`);
  await go("/");
  const text = await page.locator("body").innerText();
  for (const v of [n(base.statutes), n(base.cases), routed["R@5"].toFixed(3)]) expect(text.includes(v), `landing does not show ${v}`);
  expect(await overflow() === 0, "landing scrolls sideways");
  return `${n(base.statutes)} provisions, ${n(base.cases)} judgments, R@5 ${routed["R@5"].toFixed(3)}${stats.updates ? `; serving ${stats.updates.generation}` : ""}`;
});
check("landing: example question opens Counsel and is answered", async () => {
  await go("/");
  const first = page.locator("main button.link, button.link").first();
  const q = await first.innerText();
  const p = api("chat"); await first.click(); await page.waitForURL(/\/app\/counsel/); const r = await p;
  expect(r.status() === 200, "chat " + r.status());
  return q;
}, { llm: true });
check("overview: statistics match the API, 19 modules listed", async () => {
  const stats = await json("/stats");
  await go("/app", 1500);
  const text = await main();
  for (const v of [n(stats.corpus.total), n(stats.corpus.statutes), n(stats.corpus.cases)]) expect(text.includes(v), `overview does not show ${v}`);
  const links = await page.locator("main section[aria-labelledby=modules] a").count();
  expect(links === 19, `expected 19 module links, found ${links}`);
  return `${n(stats.corpus.total)} documents`;
});

// ---------------------------------------------------------------------------------------------- ask and learn
check("counsel: answer with citations, sources, simpler wording, follow-ups, clear", async () => {
  await go("/app");
  await page.getByLabel("Ask a legal question").first().fill("Is registration of an FIR mandatory when a cognizable offence is disclosed?");
  const p = api("chat"); await page.getByRole("button", { name: /Ask Counsel/ }).click(); const r = await p;
  expect(r.status() === 200, "chat " + r.status());
  const body = await r.json();
  expect(body.passages.length > 0 && body.passages.some(x => x.used), "no passage was cited");
  await page.getByRole("button", { name: "Copy" }).first().waitFor({ timeout: 30000 });
  const s = api("simplify"); await page.getByRole("button", { name: "Explain in simpler words" }).first().click(); expect((await s).status() === 200, "simplify failed");
  await page.getByRole("button", { name: "Clear the conversation" }).click(); await page.waitForTimeout(300);
  expect(!(await main()).includes("Explain in simpler words"), "conversation not cleared");
  return `${body.passages.filter(x => x.used).length} of ${body.passages.length} passages cited; ${body.followups.length} follow-ups`;
}, { llm: true });
check("rights guides: open a guide and step through it", async () => {
  await go("/app/rights"); await page.locator("main button").first().waitFor();
  const guides = await page.locator("main button").count();
  const p = api("rights?scenario="); await page.locator("main button").first().click(); await p; await page.waitForTimeout(400);
  const next = page.getByRole("button", { name: /Next/i }); let steps = 0;
  while (await next.count() && await next.isEnabled() && steps < 15) { await next.click(); steps++; }
  expect(steps > 0, "guide has no steps");
  return `${guides} guides, ${steps + 1} steps`;
});
check("offence lookup: results with punishment and classification", async () => {
  await go("/app/offence"); await page.getByLabel("Offence").fill("theft");
  const p = api("offence?q="); await page.getByLabel("Offence").press("Enter"); const r = await p; await page.waitForTimeout(600);
  expect(r.status() === 200, "offence " + r.status());
  const cards = await page.getByRole("button", { name: "Full text" }).count();
  expect(cards > 0, "no offence cards");
  return `${cards} provisions`;
}, { llm: true });
check("glossary: search and expand a term", async () => {
  await go("/app/glossary"); await page.getByLabel("Search the glossary").fill("bail"); await page.waitForTimeout(400);
  const rows = page.locator("main button[aria-expanded]"); expect(await rows.count() > 0, "no terms for bail");
  await rows.first().click(); await page.waitForTimeout(200);
  expect((await main()).includes("Ask Counsel for an example"), "term did not expand");
  return `${await rows.count()} terms`;
});
check("bar exam trainer: start a set and see four options", async () => {
  await go("/app/trainer"); const p = api("quiz?n=");
  await page.getByRole("button", { name: /New set|Start/i }).first().click(); expect((await p).status() === 200, "quiz failed"); await page.waitForTimeout(500);
  const opts = await page.locator("main button:not([disabled])").filter({ hasNotText: /New set|Next|Finish/ }).count();
  expect(opts >= 4, `expected 4 options, found ${opts}`);
  return `${opts} options`;
});
check("bar exam trainer: answer is marked and explained", async () => {
  const c = api("quiz/check"); await page.locator("main button:not([disabled])").filter({ hasNotText: /New set|Next|Finish/ }).first().click();
  expect((await c).status() === 200, "check failed"); await page.waitForTimeout(700);
  expect(/Correct|Incorrect|correct answer/i.test(await main()), "no verdict shown");
}, { llm: true });

// ---------------------------------------------------------------------------------------------- statutes
check("provision explorer: switching Act shows that Act's sections", async () => {
  await go("/app/provisions", 1500);
  const sel = page.locator("main select").first();
  for (const act of ["Digital Personal Data Protection Act, 2023", "Indian Partnership Act, 1932", "Constitution of India, 1949"]) {
    const p = api("provision?doc_id="); await sel.selectOption({ label: act }); await p; await page.waitForTimeout(500);
    expect(await sel.inputValue() === act, `the Act selector snapped back to ${await sel.inputValue()} after choosing ${act}`);
    expect((await main()).includes(act), `the reading pane does not show ${act}`);
  }
  return "three Acts in turn";
});
check("provision explorer: search within an Act, deep link, corpus overview", async () => {
  await go("/app/provisions?doc=" + encodeURIComponent("statute::bharatiya-nyaya-sanhita-2023::103"), 1500);
  expect(/103/.test(await main()) && /murder/i.test(await main()), "deep link did not open BNS 103");
  await page.getByPlaceholder("Title or text…").fill("theft"); await api("acts/sections?act="); await page.waitForTimeout(400);
  expect(await page.locator("main aside button").count() > 0, "search within the Act returned nothing");
  const tab = page.getByRole("tab", { name: "Acts by year" }).or(page.getByRole("button", { name: "Acts by year" })).first();
  await tab.scrollIntoViewIfNeeded(); await tab.click(); await page.waitForTimeout(1200);
  expect(await page.locator("main .js-plotly-plot").count() > 0, "corpus overview chart missing");
});
check("IPC to BNS bridge: full map filters", async () => {
  await go("/app/transition", 900);
  await page.getByRole("tab", { name: /Full map/ }).or(page.getByRole("button", { name: /Full map/ })).first().click(); await page.waitForTimeout(500);
  await page.getByLabel("Filter the map").fill("420"); await page.waitForTimeout(400);
  const rows = await page.locator("main table tbody tr").count();
  expect(rows >= 1 && /318/.test(await main()), "IPC 420 does not map to BNS 318");
  return `${rows} row`;
});
check("IPC to BNS bridge: section 302 with the differences", async () => {
  // Asserts on the rendered result, not on the response: with the diff already cached the reply can land before a
  // response listener would be attached, and then the wait never ends.
  await go("/app/transition"); await page.getByPlaceholder("e.g. 302").fill("302");
  await page.getByPlaceholder("e.g. 302").press("Enter");
  const shown = await page.waitForFunction(() => /103/.test(document.querySelector("main")?.innerText ?? ""), null, { timeout: 120000 }).then(() => true, () => false);
  expect(shown, "IPC 302 does not bridge to BNS 103");
}, { llm: true });
check("compare provisions: a preset comparison", async () => {
  await go("/app/compare", 900);
  const p = api("compare"); await page.locator("main button").filter({ hasText: /vs|→/ }).first().click(); expect((await p).status() === 200, "compare failed"); await page.waitForTimeout(900);
  expect(await page.locator("main table tbody tr").count() > 0, "no comparison matrix");
}, { llm: true });
check("knowledge graph: find a judgment added in v2, centre on it, list view", async () => {
  await goFor("/app/graph", "kg/neighborhood?node=");
  await page.getByPlaceholder("Concept, section, case…").fill("Arnesh Kumar"); await api("kg/search?q=", 20000); await page.waitForTimeout(500);
  const hit = page.locator("main button").filter({ hasText: /Arnesh Kumar/ }).first(); expect(await hit.count() > 0, "Arnesh Kumar is not in the graph");
  const p = api("kg/neighborhood?node=", 30000); await hit.click(); expect((await p).status() === 200, "neighbourhood failed"); await page.waitForTimeout(900);
  await page.getByRole("button", { name: /Show as a list/ }).click(); await page.waitForTimeout(400);
  const rows = await page.locator("main table tbody tr, main li").count(); expect(rows > 0, "list view is empty");
  return `${rows} links`;
});
check("limitation clock: periods, filter, another date", async () => {
  await goFor("/app/limitation", "limitation?start=");
  const all = await page.locator("main table tbody tr").count();
  await page.getByPlaceholder(/cheque, appeal/).fill("cheque"); await page.waitForTimeout(400);
  const some = await page.locator("main table tbody tr").count();
  expect(all > some && some > 0, `filter did not narrow the list (${all} -> ${some})`);
  const p = api("limitation?start=", 20000); await page.locator("main input[type=date]").first().fill("2025-01-15"); expect((await p).status() === 200, "date change failed");
  return `${all} matters`;
});

// ---------------------------------------------------------------------------------------------- documents
const FIR = "FIR No. 212/2024, P.S. Koramangala. The complainant states that on 4 March 2024 the accused, her husband, and his mother demanded Rs 5 lakh as additional dowry, beat her and threw her out of the matrimonial home. Offences under Sections 498A and 323 of the Indian Penal Code and Sections 3 and 4 of the Dowry Prohibition Act, 1961 are alleged.";
check("document analyzer: finds the provisions a document relies on", async () => {
  await go("/app/analyze"); await page.locator("main textarea").first().fill(FIR);
  const p = api("analyze"); await page.getByRole("button", { name: /Scan provi/ }).click(); expect((await p).status() === 200, "analyze failed"); await page.waitForTimeout(700);
  const text = await main(); expect(/498A/.test(text) && /Dowry Prohibition/.test(text), "did not find 498A and the Dowry Prohibition Act");
});
check("document analyzer: writes a brief", async () => {
  const p = api("analyze"); await page.locator("main button").filter({ hasText: /brief/i }).first().click(); expect((await p).status() === 200, "brief failed"); await page.waitForTimeout(900);
  expect(await page.getByRole("button", { name: /Copy/ }).count() > 0, "no brief shown");
}, { llm: true });
for (const [name, route, endpoint, marker] of [["judgment summarizer", "/app/summarize", "summarize", /Holding|Ratio/i], ["case timeline", "/app/timeline", "timeline", /20\d\d/], ["argument arena", "/app/arena", "argue", /bench/i]])
  check(`${name}: sample input`, async () => {
    await go(route); const p = api(endpoint); await page.getByRole("button", { name: /sample/i }).click();
    expect((await p).status() === 200, endpoint + " failed"); await page.waitForTimeout(900);
    expect(marker.test(await main()), "result is missing its main section");
  }, { llm: true });
check("citation verifier: real and invented sections, including new Acts", async () => {
  await go("/app/verify");
  await page.locator("main textarea").first().fill("Consent is governed by Section 6 of the Digital Personal Data Protection Act, 2023 and Section 4 of the Indian Partnership Act, 1932. The accused relies on Section 999 of the Indian Penal Code.");
  const p = api("verify"); await page.getByRole("button", { name: /Verify citations/ }).click(); const r = await p; expect(r.status() === 200, "verify failed");
  const found = (await r.json()).citations.map(c => [c.section, c.found]);
  expect(JSON.stringify(found) === JSON.stringify([["6", true], ["4", true], ["999", false]]), "unexpected verdicts: " + JSON.stringify(found));
  return "2 real, 1 invented";
});
check("drafting studio: templates load", async () => {
  expect((await goFor("/app/draft", "draft/templates")).status() === 200, "templates failed");
  const options = await page.locator("main select").first().locator("option").count(); expect(options > 3, "no templates");
  return `${options} templates`;
});
check("drafting studio: writes a draft", async () => {
  const fields = page.locator("main input, main textarea");
  for (let i = 0; i < await fields.count(); i++) if (await fields.nth(i).isEditable()) await fields.nth(i).fill(i === 0 ? "Asha Menon" : "Cheque no. 004521 for Rs 2,40,000 dated 10 January 2025 was returned unpaid on 14 January 2025 for insufficient funds.");
  const p = api("draft"); await page.getByRole("button", { name: /Write the draft/ }).click(); expect((await p).status() === 200, "draft failed"); await page.waitForTimeout(900);
  expect(await page.getByRole("button", { name: /Copy/ }).count() > 0, "no draft shown");
}, { llm: true });

// ---------------------------------------------------------------------------------------------- evaluation
check("retrieval lab: traces a question through every retriever", async () => {
  await go("/app/lab"); await page.locator("main form input").first().fill("Can police arrest without a warrant for an offence punishable with up to seven years?");
  const p = api("retrieve/trace"); await page.getByRole("button", { name: "Trace" }).click(); expect((await p).status() === 200, "trace failed"); await page.waitForTimeout(1500);
  const text = await main(); expect(/Dense/.test(text) && /BM25/.test(text) && /Graph/.test(text), "a retriever list is missing");
  expect(await page.locator("main .js-plotly-plot").count() >= 1, "charts missing");
});
for (const v of ["ablation", "landscape", "fusion", "chunking", "finetune", "rerank", "latency", "quality", "corpus", "raw"])
  check(`analytics: ${v} view renders real numbers`, async () => {
    await go("/app/analytics" + (v === "ablation" ? "" : "?view=" + v), 400);
    await page.locator("main .js-plotly-plot, main table").first().waitFor({ timeout: 30000 }); await page.waitForTimeout(1200);
    const text = await main(); const bad = text.match(/NaN|undefined|Infinity|\[object Object\]/);
    expect(!bad, `"${bad}" on screen`);
    const toggle = page.getByRole("button", { name: "View as table" }).first();
    if (await toggle.count()) { await toggle.click(); await page.waitForTimeout(300); expect(await page.locator("main table tbody tr").count() > 0, "table view is empty"); }
    expect(await overflow() === 0, "page scrolls sideways");
  });
check("methodology: corpus table adds up", async () => {
  const stats = await json("/stats");
  await go("/app/methodology", 1200);
  const text = await main(); expect(text.includes(n(stats.corpus.total)) && !/NaN|undefined/.test(text), "corpus total missing or malformed");
});

// ---------------------------------------------------------------------------------------------- law updates
/** An API started before /updates/pending existed answers 404 there; the page shows its empty state, which is correct. */
const forgivePending = () => { const keep = problems.filter(p => !/HTTP 404 \/updates\/pending/.test(p)); problems.length = 0; problems.push(...keep); };
const longDate = iso => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || ""); return m ? `${Number(m[3])} ${["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"][Number(m[2]) - 1]} ${m[1]}` : ""; };
check("law updates: what is served agrees with /updates/status", async () => {
  const r = await fetch(BASE + "/api/updates/status");
  if (r.status === 404) return "skipped: this API has no update routes";
  const st = await r.json();
  await goFor("/app/updates", "updates/status", 1200);
  await page.locator("#serving").waitFor({ timeout: 20000 });
  const text = await main();
  expect(text.includes(`Base ${st.base_version}`), `does not show base corpus ${st.base_version}`);
  expect(st.generation ? text.includes(st.generation) : text.includes("no updates taken in"), st.generation ? `does not show generation ${st.generation}` : "does not say that no updates were taken in");
  if (st.updated_at) expect(text.includes(longDate(st.updated_at)), "the date of the last update is missing");
  for (const s of st.sources) expect(text.includes(s.label), `source ${s.label} is not listed`);
  const engine = st.serving === null ? "Not loaded" : (st.serving.generation ?? null) === (st.generation ?? null) ? "Matches" : "Differs";
  expect(text.includes(engine), `engine state should read "${engine}"`);
  expect(!/NaN|undefined|\[object Object\]/.test(text), "malformed value on the page");
  expect(await page.locator("main section[aria-labelledby=modules]").count() === 0, "the updates page should not list modules");
  forgivePending();
  return `${st.generation ?? "base only"}, ${st.sources.length} sources`;
});
check("law updates: history lists the runs and opens one", async () => {
  const r = await fetch(BASE + "/api/updates/history?limit=50");
  if (r.status === 404) return "skipped: this API has no update routes";
  const runs = await r.json();
  await goFor("/app/updates", "updates/history", 1200);
  const sec = page.locator("main section").filter({ has: page.getByRole("heading", { name: "Run history" }) });
  if (!runs.length) { expect((await sec.innerText()).includes("No update has been run yet"), "no empty state for an empty history"); forgivePending(); return "no runs yet"; }
  const rows = sec.locator("tbody tr"); expect(await rows.count() === runs.length, `expected ${runs.length} runs, found ${await rows.count()}`);
  await rows.first().locator("button").first().click(); await page.waitForTimeout(800);
  expect((await sec.innerText()).includes(`Run ${runs[0].run_id}`), "selecting a run did not open its details");
  forgivePending();
  return `${runs.length} runs; newest ${runs[0].status}`;
});
check("law updates: the not-in-force register is searchable", async () => {
  const r = await fetch(BASE + "/api/updates/register");
  if (r.status === 404) return "skipped: this API has no update routes";
  const reg = await r.json();
  await goFor("/app/updates", "updates/register", 1000);
  const sec = page.locator("main section").filter({ has: page.getByRole("heading", { name: "Not in force" }) });
  const rows = sec.locator("tbody tr");
  expect(await rows.count() === reg.length, `expected ${reg.length} register rows, found ${await rows.count()}`);
  await page.getByLabel("Search the register").fill("Indian Penal Code"); await page.waitForTimeout(300);
  const some = await rows.count();
  expect(some > 0 && some < reg.length, `search did not narrow the register (${reg.length} -> ${some})`);
  expect((await sec.innerText()).includes("Bharatiya Nyaya Sanhita, 2023"), "the IPC row does not name its successor");
  forgivePending();
  return `${reg.length} entries, ${some} for the IPC`;
});
check("retrieval lab: a repealed provision carries its tag and note", async () => {
  await go("/app/lab"); await page.locator("main form input").first().fill("what is the punishment for cheating");
  const p = api("retrieve/trace"); await page.getByRole("button", { name: "Trace" }).click(); const res = await p; expect(res.status() === 200, "trace failed");
  const repealed = (await res.json()).final.filter(x => x.status?.state === "repealed");
  expect(repealed.length > 0, "the API returned no repealed passage for this query (is the status register loaded?)");
  const list = page.locator("section[aria-labelledby=final-passages]"); await list.waitFor();
  const tag = list.locator("[tabindex='0']").filter({ hasText: /^Repealed$/ }).first(); await tag.waitFor({ timeout: 10000 });
  await tag.focus(); await page.waitForTimeout(200);
  const tip = list.locator("[role=tooltip]").filter({ hasText: repealed[0].status.note.slice(0, 40) }).first();
  expect(await tip.isVisible(), "the note did not open on keyboard focus");
  return `${repealed.length} repealed passages: ${repealed[0].citation}`;
});

// ---------------------------------------------------------------------------------------------- workspace and shell
check("case files: save, annotate, survive a reload, remove", async () => {
  await page.evaluate(() => localStorage.removeItem("lawline.files"));
  await go("/app/rights"); const p = api("rights?scenario="); await page.locator("main button").first().click(); await p; await page.waitForTimeout(400);
  await page.getByRole("button", { name: "Save to case file" }).first().click(); await page.waitForTimeout(300);
  await go("/app/files");
  const rows = page.locator("main button[aria-expanded]"); expect(await rows.count() === 1, `expected 1 saved item, found ${await rows.count()}`);
  await rows.first().click(); await page.getByPlaceholder("Add a note for this item…").first().fill("check with the client");
  await page.reload(); await page.waitForTimeout(700);
  await page.locator("main button[aria-expanded]").first().click();
  expect(await page.getByPlaceholder("Add a note for this item…").first().inputValue() === "check with the client", "note was lost on reload");
  await page.getByRole("button", { name: "Remove from case file" }).first().click(); await page.waitForTimeout(200);
  expect(await page.locator("main button[aria-expanded]").count() === 0, "item was not removed");
});
check("settings: accent persists across a reload", async () => {
  await go("/app/settings"); await page.getByRole("radio").nth(1).click();
  const accent = await page.evaluate(() => document.documentElement.dataset.accent);
  await page.reload(); await page.waitForTimeout(500);
  expect(await page.evaluate(() => document.documentElement.dataset.accent) === accent && accent !== "oxblood", "accent did not persist");
  await page.getByRole("radio").first().click();
});
check("shell: palette opens a module by name, shortcuts, case-file drawer", async () => {
  await go("/app");
  await page.keyboard.press("Meta+k"); await page.getByRole("dialog").waitFor();
  await page.keyboard.type("limitation"); await page.waitForTimeout(200); await page.keyboard.press("Enter"); await page.waitForURL(/\/app\/limitation/, { timeout: 5000 });
  await page.locator("h1").first().click();
  await page.keyboard.press("g"); await page.keyboard.press("p"); await page.waitForURL(/\/app\/provisions/, { timeout: 5000 });
  await page.keyboard.press("Shift+?"); await page.getByRole("dialog").waitFor(); await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /Case file/ }).first().click(); await page.getByRole("dialog").waitFor(); await page.keyboard.press("Escape");
});
check("phone width: no page scrolls sideways", async () => {
  await page.evaluate(() => localStorage.setItem("lawline.activity", JSON.stringify({ list: [{ at: Date.now(), kind: "ask", text: "Can police arrest without a warrant for an offence punishable with imprisonment of up to seven years under the code?", to: "/app/counsel" }] })));
  await page.setViewportSize({ width: 390, height: 844 });
  const wide = [];
  for (const r of ["/", "/app", "/app/counsel", "/app/rights", "/app/offence", "/app/glossary", "/app/trainer", "/app/provisions", "/app/transition", "/app/compare", "/app/graph", "/app/limitation", "/app/analyze", "/app/summarize", "/app/timeline", "/app/arena", "/app/verify", "/app/draft", "/app/lab", "/app/analytics?view=corpus", "/app/methodology", "/app/files", "/app/settings", "/app/updates"]) {
    await go(r, 1300); const o = await overflow(); if (o > 0) wide.push(`${r} +${o}px`);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  expect(!wide.length, wide.join(", "));
  forgivePending();
  return "24 routes";
});

// ---------------------------------------------------------------------------------------------- robustness (routed, no model calls)
const isApi = u => /\/api\/|:8000\//.test(u.href);
const fulfil = (body, ms = 0) => async r => { if (ms) await new Promise(f => setTimeout(f, ms)); await r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) }); };
check("glossary: typing a search adds no history entry per keystroke", async () => {
  await go("/app/glossary"); const before = await page.evaluate(() => history.length);
  await page.getByLabel("Search the glossary").click(); await page.keyboard.type("bail"); await page.waitForTimeout(300);
  const after = await page.evaluate(() => history.length);
  expect(after === before, `history grew from ${before} to ${after}`);
});
check("rights guides: a guide reached through Back starts at step 1", async () => {
  await go("/app/rights"); await page.locator("main button").first().waitFor();
  let p = api("rights?scenario="); await page.locator("main button").first().click(); await p; await page.waitForTimeout(300);
  await page.getByRole("button", { name: "All guides" }).click(); await page.locator("main button").nth(1).waitFor();
  p = api("rights?scenario="); await page.locator("main button").nth(1).click(); await p; await page.waitForTimeout(300);
  await page.getByRole("button", { name: /Next/i }).click(); await page.getByRole("button", { name: /Next/i }).click();
  expect(/Step 3 of/.test(await main()), "Next did not advance the guide");
  await page.goBack(); await page.goBack(); await page.waitForTimeout(600);      // to the first guide through history alone, with no click to reset the step
  expect(/Step 1 of/.test(await main()), "a guide reached through history kept the other guide's step: " + ((await main()).match(/Step \d+ of \d+/) || ["no step shown"])[0]);
});
check("api down: pages say the request failed instead of loading forever", async () => {
  await page.route(isApi, r => r.abort());
  const silent = [];
  try {
    for (const r of ["/app", "/app/provisions", "/app/compare", "/app/graph"]) {
      await page.goto(BASE + r);
      if (!await page.locator("main [role=alert]").first().waitFor({ timeout: 8000 }).then(() => true, () => false)) silent.push(r);
    }
  } finally { await page.unroute(isApi); }
  expect(!silent.length, "no error shown on " + silent.join(", "));
  return "4 routes";
});
check("citation verifier: the marked text is the text that was checked", async () => {
  await go("/app/verify");
  await page.locator("main textarea").first().fill("The accused relies on Section 999 of the Indian Penal Code.");
  const p = api("verify"); await page.getByRole("button", { name: /Verify citations/ }).click(); await p; await page.waitForTimeout(300);
  await page.locator("main textarea").first().fill("Something else entirely.");
  expect((await main()).includes("The accused relies on"), "the marked text followed later edits to the box");
});
check("bar exam trainer: a failed check can be retried", async () => {
  await go("/app/trainer"); const q = api("quiz?n=");
  await page.getByRole("button", { name: /New set|Start/i }).first().click(); await q; await page.waitForTimeout(400);
  let calls = 0;
  await page.route(u => isApi(u) && u.pathname.endsWith("/quiz/check"), r => ++calls === 1 ? r.abort() : fulfil({ correct: true, answer: 0, explanation: "Because the text says so.", passages: [] })(r));
  try {
    const opts = page.locator("main button:not([disabled])").filter({ hasNotText: /New set|Next|Finish/ });
    await opts.first().click(); await page.locator("main [role=alert]").waitFor({ timeout: 8000 });
    expect(await opts.count() >= 4, "options stayed locked after a failed check");
    await opts.first().click(); await page.getByRole("button", { name: /Next question/ }).waitFor({ timeout: 8000 });
  } finally { await page.unroute(u => isApi(u) && u.pathname.endsWith("/quiz/check")); }
});
check("model output with missing lists and loose dates renders, on Indian time", async () => {
  const c2 = await browser.newContext({ viewport: { width: 1440, height: 1000 }, timezoneId: "Asia/Kolkata" }); const p2 = await c2.newPage();
  const errs = []; p2.on("pageerror", e => errs.push(String(e).slice(0, 160)));
  try {
    await p2.route(u => isApi(u) && u.pathname.endsWith("/timeline"), fulfil({ events: [{ date: "2023-01-03", label: "Agreement signed", detail: "d", kind: "contract" }, { date: "early 2023", label: "Price raised", detail: "d", kind: "notice" }, { date: "2023-05", label: "Legal notice", detail: "d", kind: "notice" }] }));
    await p2.goto(BASE + "/app/timeline"); await p2.getByRole("button", { name: /sample/i }).click(); await p2.locator("main .js-plotly-plot").waitFor({ timeout: 10000 });
    const xs = await p2.evaluate(() => document.querySelector("main .js-plotly-plot").data[0].x);
    expect(JSON.stringify(xs) === JSON.stringify(["2023-01-03", "2023-05-01"]), "timeline dates on the chart: " + JSON.stringify(xs));
    await p2.route(u => isApi(u) && u.pathname.endsWith("/summarize"), fulfil({ summary: { title: "State v. Kumar", court: null, year: null, parties: "State v. Kumar", holding: "Conviction altered.", ratio: "No premeditation.", outcome: "partly allowed", one_liner: "Altered to 304 Part I." }, words: 9 }, 1500));
    await p2.route(u => isApi(u) && u.pathname.endsWith("/analyze/upload"), fulfil({ text: "The appellant was convicted under Section 302 IPC; the High Court affirmed and the appeal is partly allowed." }));
    await p2.goto(BASE + "/app/summarize");
    await p2.locator("main input[type=file]").setInputFiles({ name: "judgment.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4") });
    await p2.waitForTimeout(600);
    expect(await p2.getByRole("button", { name: "Reading…" }).count() === 1, "the page stopped showing progress while the summary was still being written");
    await p2.getByText("Conviction altered.").waitFor({ timeout: 10000 });
  } finally { await c2.close(); }
  expect(!errs.length, errs.join(" | "));
});

/** A one-page PDF holding one line of text, built by hand so the test needs no fixture file. */
const pdf = text => {
  const stream = `BT /F1 12 Tf 72 720 Td (${text.replace(/[()\\]/g, "\\$&")}) Tj ET`;
  const objs = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
    "<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
    `<</Length ${stream.length}>>\nstream\n${stream}\nendstream`, "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"];
  let out = "%PDF-1.4\n"; const at = [];
  objs.forEach((o, i) => { at.push(out.length); out += `${i + 1} 0 obj\n${o}\nendobj\n`; });
  const xref = out.length;
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n` + at.map(a => String(a).padStart(10, "0") + " 00000 n \n").join("")
    + `trailer\n<</Size ${objs.length + 1}/Root 1 0 R>>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, "latin1");
};
check("judgment summarizer: the server reads the text of an uploaded PDF", async () => {
  const summarize = u => isApi(u) && u.pathname.endsWith("/summarize");
  await page.route(summarize, fulfil({ summary: { title: "State v. Kumar", court: null, year: null, parties: "State v. Kumar", holding: "Conviction affirmed.", ratio: "The evidence was consistent.", outcome: "dismissed", one_liner: "Affirmed." }, words: 18 }));
  try {
    await go("/app/summarize");
    const up = api("analyze/upload");
    await page.locator("main input[type=file]").setInputFiles({ name: "judgment.pdf", mimeType: "application/pdf", buffer: pdf("The appellant was convicted under Section 302 of the Indian Penal Code and the High Court affirmed the conviction.") });
    expect((await up).status() === 200, "upload was refused");
    await page.getByText("Conviction affirmed.").waitFor({ timeout: 15000 });
    expect((await page.locator("main textarea").first().inputValue()).includes("convicted under Section 302"), "the text extracted from the PDF did not reach the page");
  } finally { await page.unroute(summarize); }
});
check("a page that fails to render is reported in place and the rest of the app keeps working", async () => {
  const an = await json("/analytics");
  const c2 = await browser.newContext({ viewport: { width: 1440, height: 1000 } }); const p2 = await c2.newPage();   // its own page: the render error is expected here
  try {
    await p2.route(u => isApi(u) && u.pathname.endsWith("/analytics"), fulfil({ ...an, answer_eval: {} }));
    await p2.goto(BASE + "/app/analytics?view=quality");
    await p2.locator("main [role=alert]").filter({ hasText: "This page could not be displayed" }).waitFor({ timeout: 15000 });
    const other = p2.locator("aside a", { hasText: "Methodology" });      // the Evaluation group is open on this route
    expect(await other.count() === 1, "the navigation went away with the failed page");
    await other.click(); await p2.waitForURL(/\/app\/methodology/); await p2.locator("main h1").waitFor({ timeout: 10000 });
    expect(await p2.locator("main [role=alert]").count() === 0, "the error stayed on screen after moving to another page");
  } finally { await c2.close(); }
});

check("dialogs: keys go to the topmost dialog, Tab stays inside, Escape closes one at a time", async () => {
  const dialogs = () => page.locator('[role="dialog"]').count();
  const inside = sel => page.evaluate(s => !!document.activeElement?.closest(s), sel);
  await go("/app", 1000);
  await page.getByRole("button", { name: /Case files/ }).click(); await page.waitForTimeout(400);
  await page.keyboard.press("Tab"); expect(await inside('aside[role="dialog"]'), "Tab left the case-file drawer");
  await page.keyboard.press("Control+k"); await page.waitForTimeout(400); await page.keyboard.type("gloss");
  expect(await page.locator('[aria-label="Search and jump"] input').inputValue() === "gloss", "typing did not reach the palette opened over the drawer");
  await page.keyboard.press("Tab"); expect(await inside('div[aria-label="Search and jump"]'), "Tab pulled focus out of the palette");
  await page.keyboard.press("Escape"); await page.waitForTimeout(300);
  expect(await dialogs() === 1 && await page.locator('aside[role="dialog"]').count() === 1, "Escape in the palette did not close the palette alone");
  await page.keyboard.press("Tab"); await page.keyboard.press("Escape"); await page.waitForTimeout(300);
  expect(await dialogs() === 0, "Escape did not close the drawer");
  expect(await page.evaluate(() => /Case files/.test(document.activeElement?.getAttribute("aria-label") || "")), "focus did not return to the button that opened the drawer");
});

// ---------------------------------------------------------------------------------------------- legal content and honesty
// Checks for the legal-content round: calendar periods, statuses, Act matching, the Bridge's wording, and what each page
// shows when the model misbehaves or is unavailable. Model replies are routed (mocked) so these spend no quota.
/** Drop the expected HTTP error a mocked route produced, keeping any other problem. */
const forgive = re => { const keep = problems.filter(p => !re.test(p)); problems.length = 0; problems.push(...keep); };
const row = (re) => page.locator("main table tbody tr").filter({ hasText: re }).first();
check("limitation clock: calendar years, and the cheque complaint counted from the notice date", async () => {
  await goFor("/app/limitation", "limitation?start=");
  const dates = page.locator("main input[type=date]");
  if (await dates.nth(0).inputValue() !== "2026-12-06") { const p0 = api("limitation?start=2026-12-06", 20000); await dates.nth(0).fill("2026-12-06"); expect((await p0).status() === 200, "date change failed"); await page.waitForTimeout(400); }
  const contract = await row(/breach of contract/).innerText();
  expect(contract.includes("3 years") && contract.includes("6 Dec 2029"), "three years from 6 Dec 2026 should end on 6 Dec 2029: " + contract.replace(/\s+/g, " ").slice(0, 160));
  const notice = await row(/demand notice/).innerText(), complaint = await row(/criminal complaint/).innerText();
  expect(notice.includes("5 Jan 2027"), "cheque notice deadline should be 5 Jan 2027");
  expect(complaint.includes("22 Jan 2027") && /Assumes the notice was received/.test(complaint), "complaint deadline without a receipt date should be 22 Jan 2027, with the assumption stated");
  const p = api("limitation?start=", 20000); await dates.nth(1).fill("2027-01-10"); const r = await p; expect(r.url().includes("notice_received=2027-01-10"), "the receipt date was not sent"); await page.waitForTimeout(400);
  const after = await row(/criminal complaint/).innerText();
  expect(after.includes("26 Feb 2027") && !/Assumes the notice/.test(after), "with the notice received on 10 Jan 2027 the complaint deadline should be 26 Feb 2027");
  expect((await main()).includes("first day is excluded"), "the counting method is not stated");
  return "2029-12-06; notice 2027-01-05; complaint 2027-01-22, then 2027-02-26";
});
check("citation verifier: struck-down section, the Limitation Act, two sections in one span", async () => {
  await go("/app/verify");
  await page.locator("main textarea").first().fill("The accused was charged under Sections 302 and 307 IPC and Section 497 IPC. Delay is condoned under Section 5 of the Limitation Act.");
  const p = api("verify"); await page.getByRole("button", { name: /Verify citations/ }).click(); const r = await p; expect(r.status() === 200, "verify failed");
  const cs = (await r.json()).citations; await page.waitForTimeout(300);
  const c497 = cs.find(c => c.section === "497"), c5 = cs.find(c => c.section === "5");
  expect(c497?.status?.state === "struck_down", "IPC 497 is not reported as struck down");
  expect(c5?.act_guess === "Limitation Act, 1963", `Section 5 resolved to ${c5?.act_guess}`);
  const text = await main();
  expect(/Struck down\./.test(text) && text.includes("Joseph Shine"), "the struck-down note is not shown");
  expect(text.includes("Limitation Act, 1963") && !text.includes("Delimitation"), "the Limitation Act is not named");
  const items = page.locator("main li").filter({ hasText: /From “Sections 302 and 307 IPC”/ });
  expect(await items.count() === 2, `expected two citations from the shared span, found ${await items.count()}`);
  return cs.map(c => `${c.section}:${c.verdict}`).join(", ");
});
check("IPC to BNS bridge: IPC 380 maps to BNS 305 in the full map", async () => {
  await go("/app/transition", 900);
  await page.getByRole("tab", { name: /Full map/ }).or(page.getByRole("button", { name: /Full map/ })).first().click(); await page.waitForTimeout(400);
  await page.getByLabel("Filter the map").fill("380"); await page.waitForTimeout(400);
  const r = page.locator("main table tbody tr").filter({ hasText: /IPC 380(?!\d)/ }).first();
  expect(await r.count() === 1 && /BNS 305/.test(await r.innerText()), "IPC 380 does not map to BNS 305");
});
check("IPC to BNS bridge: an unmapped section says there is no curated mapping", async () => {
  await goFor("/app/transition?act=IPC&section=511", "transition?act=", 600);
  const text = await main();
  expect(text.includes("No curated mapping") && /does not mean the section was dropped/.test(text), "the no-mapping wording is missing");
  expect(/maps \d+ of the IPC's 511 numbered sections/.test(text), "the coverage of the curated table is not stated");
  expect(!/repealed without|may have been repealed/i.test(text), "the page still suggests the section was repealed");
  expect(/Repealed/.test(text), "the IPC section does not carry its status");
});
check("IPC to BNS bridge: IPC 380 opens BNS 305", async () => {
  await go("/app/transition?act=IPC&section=380");
  const shown = await page.waitForFunction(() => /BNS · Section 305/.test(document.querySelector("main")?.innerText ?? ""), null, { timeout: 120000 }).then(() => true, () => false);
  expect(shown, "IPC 380 does not bridge to BNS 305");
}, { llm: true });
check("offence lookup: dowry death is not graded Capital and names its successor", async () => {
  const p = api("offence?q="); await go("/app/offence?q=dowry%20death"); const r = await p; expect(r.status() === 200, "offence " + r.status());
  await page.getByRole("button", { name: "Full text" }).first().waitFor({ timeout: 30000 });
  const grades = await page.locator("main dl dd").allInnerTexts();
  expect(!grades.some(g => /^Capital/.test(g.trim())), "a dowry-death provision is graded Capital");
  const rows = (await r.json()).results; const ipc = rows.find(x => x.section === "304B");
  expect(ipc && ipc.punishment.death === false, "IPC 304B is parsed as allowing death");
  if (ipc?.successor_sections?.length) expect((await main()).includes(`BNS s.${ipc.successor_sections[0].section}`), "the BNS successor is not linked");
  return rows.map(x => `${x.act.startsWith("Indian") ? "IPC" : "BNS"} ${x.section}`).join(", ");
}, { llm: true });
check("judgment summarizer: a quotation not in the text is flagged", async () => {
  const sum = u => isApi(u) && u.pathname.endsWith("/summarize");
  await page.route(sum, fulfil({ summary: { title: "Ramesh Kumar v. State of Rajasthan", court: "Supreme Court", year: 2019, parties: "Ramesh Kumar v. State of Rajasthan", facts: ["f"], issues: ["i"], holding: "Conviction altered.", ratio: "No premeditation.", provisions: [], precedents: [], outcome: "partly allowed", one_liner: "Altered to 304 Part I.", key_quotes: ["the single blow did not show an intention to cause death", "justice delayed is justice denied"] }, passages: [], words: 200, quotes_dropped: 1 }));
  try {
    await go("/app/summarize"); await page.getByRole("button", { name: /sample/i }).click(); await page.getByText("Conviction altered.").waitFor({ timeout: 10000 });
    const quotes = page.locator("main section").filter({ has: page.getByRole("heading", { name: "Key quotations" }) });
    const t = await quotes.innerText();
    expect((t.match(/Not found in the text/g) || []).length === 1, "exactly the invented quotation should be flagged");
    expect((await main()).includes("1 quotation the model offered was not found in your text"), "quotes_dropped is not reported");
  } finally { await page.unroute(sum); }
});
check("argument arena: no percentage, and the comparison is not a prediction", async () => {
  const argue = u => isApi(u) && u.pathname.endsWith("/argue");
  const arg = (point, c) => ({ point, basis: "b", citations: c, strength: 3 });
  await page.route(argue, fulfil({ issues: ["Was it murder?"], side_a: { name: "Prosecution", arguments: [arg("Intent from the weapon", [1])] }, side_b: { name: "Defence", arguments: [arg("Sudden fight", [])] }, pivotal_facts: ["One blow"], likely_outcome: "The defence's arguments are stronger on these facts.", confidence: 0.72, questions_bench_may_ask: ["Was there premeditation?"], outcome_note: "The comparison is the model's coaching view of the arguments, not a prediction of how a court will decide.", citations_removed: 2,
    passages: [{ rank: 1, citation: "IPC s.300", text: "Murder.", sources: ["faiss"], score: 1 }] }));
  try {
    await go("/app/arena"); await page.getByRole("button", { name: /sample/i }).click(); await page.getByText("The defence's arguments are stronger").waitFor({ timeout: 10000 });
    const text = await main();
    expect(!/\d\s?%/.test(text), "a percentage is shown");
    expect(text.includes("not a prediction"), "the comparison is not labelled as the model's view");
    expect(text.includes("2 passage numbers the model cited did not match"), "citations_removed is not reported");
  } finally { await page.unroute(argue); }
});
check("compare provisions: any Act can be searched, not only the first sixty", async () => {
  await go("/app/compare", 900);
  const act = page.getByPlaceholder("Search Acts by name…"); await act.click(); await act.fill("Hindu Marriage Act, 1955"); await page.waitForTimeout(200);
  const p = api("acts/sections?act=Hindu", 20000); await page.getByPlaceholder("Section number or title in this Act…").fill("13B"); expect((await p).status() === 200, "section search failed"); await page.waitForTimeout(400);
  const hit = page.locator("main ul button").filter({ hasText: /13B/ }); expect(await hit.count() > 0, "HMA 13B was not found through the Act search");
  return `${(await json("/acts")).length} Acts offered`;
});
check("document analyzer: a .txt upload puts the file's text in the box", async () => {
  await go("/app/analyze");
  const p = api("analyze/upload", 30000);
  await page.locator("main input[type=file]").setInputFiles({ name: "fir.txt", mimeType: "text/plain", buffer: Buffer.from(FIR) });
  expect((await p).status() === 200, "upload failed"); await page.waitForTimeout(500);
  expect((await page.locator("main textarea").first().inputValue()).trim() === FIR, "the box does not hold the file's text");
  expect((await main()).includes("Text read from fir.txt"), "the page does not say where the text came from");
});
check("document analyzer: with the model failing, the scan is kept and the reason shown", async () => {
  const an = u => isApi(u) && u.pathname.endsWith("/analyze");
  await page.route(an, fulfil({ mentions: { acts: ["Indian Penal Code, 1860"], sections: ["498A"], bare: [], articles: [], concepts: [] }, words: 60, provisions: [{ citation: "IPC s.498A", doc_id: "statute::indian-penal-code-1860::498A", text: "Husband or relative of husband of a woman subjecting her to cruelty." }], related: [], brief: null, degraded: { reason: "The language model is unavailable right now, so no brief was written." } }));
  try {
    await go("/app/analyze"); await page.locator("main textarea").first().fill(FIR);
    await page.locator("main button").filter({ hasText: /brief/i }).first().click(); await page.getByText("No brief was written", { exact: true }).waitFor({ timeout: 10000 });
    const text = await main(); expect(text.includes("so no brief was written") && text.includes("IPC s.498A"), "the reason or the scan is missing");
  } finally { await page.unroute(an); }
});
check("drafting studio: with the model failing, the provisions found are still listed", async () => {
  const dr = u => isApi(u) && u.pathname.endsWith("/draft");
  await page.route(dr, r => r.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ detail: "The language model is unavailable right now.", passages: [{ rank: 1, citation: "Negotiable Instruments Act, 1881 s.138", sources: ["bm25"], text: "Dishonour of cheque for insufficiency of funds." }] }) }));
  try {
    await goFor("/app/draft", "draft/templates"); await page.getByRole("button", { name: /Write the draft/ }).click();
    await page.getByText("No draft was written").waitFor({ timeout: 10000 });
    expect((await main()).includes("Negotiable Instruments Act, 1881 s.138"), "the passages from the 503 body are not shown");
    forgive(/HTTP 503 \/draft/);
  } finally { await page.unroute(dr); }
});
check("knowledge graph: ?node= opens there, and the Provision Explorer links to it", async () => {
  const node = "sec:indian-penal-code-1860:302";
  const r = await goFor("/app/graph?node=" + encodeURIComponent(node), "kg/neighborhood?node=");
  expect(decodeURIComponent(r.url()).includes("node=" + node), "the neighbourhood request is not for " + node);
  await go("/app/provisions?doc=" + encodeURIComponent("statute::indian-penal-code-1860::302"), 1200);
  const p = api("kg/neighborhood?node=", 30000); await page.getByRole("button", { name: "Graph", exact: true }).click(); const r2 = await p;
  expect(decodeURIComponent(r2.url()).includes("node=" + node), "the Graph button did not open " + node);
});
check("knowledge graph: \"Article 21\" finds the Constitution article", async () => {
  await goFor("/app/graph", "kg/neighborhood?node=");
  const p = api("kg/search?q=", 20000); await page.getByPlaceholder("Concept, section, case…").fill("Article 21"); const hits = await (await p).json(); await page.waitForTimeout(400);
  expect(hits[0]?.id === "sec:constitution-of-india-1949:21", "first hit is " + hits[0]?.id);
  expect(await page.locator("main button").filter({ hasText: /Article 21, Constitution of India/ }).count() > 0, "the article is not offered in the results");
});
const NARRATIVE = "The accused, a neighbour of the complainant, had quarrelled with him for several months over a boundary wall between their houses in the village. On the night of the incident the accused, along with two others, entered the complainant's courtyard carrying sticks and an iron rod. They abused him, and when his brother tried to intervene the accused struck the brother on the head with the iron rod, causing a fracture of the skull. The others beat the complainant with sticks, causing bruises on his arms and back. Neighbours gathered and the accused ran away, threatening to kill the family if they went to the police. The injured brother was taken to the district hospital, where the doctor recorded the injury as grievous and dangerous to life. The complainant lodged a report at the police station the next morning naming all three accused and the weapons used.";
check("retrieval lab: a long fact pattern with no scope returns provisions and judgments alternately", async () => {
  await go("/app/lab"); await page.locator("main form input").first().fill(NARRATIVE);
  const p = api("retrieve/trace"); await page.getByRole("button", { name: "Trace" }).click(); const r = await p; expect(r.status() === 200, "trace failed");
  const t = await r.json(); const order = Object.values(t.per_retriever).flat().map(x => x.doc_type);
  expect(t.route === "narrative", "a " + NARRATIVE.split(" ").length + "-word narrative was routed as a question");
  expect(order[0] === "statute" && order[1] === "case" && order[2] === "statute", "not alternating from a provision: " + order.slice(0, 5).join(", "));
  await page.waitForTimeout(500); expect((await main()).includes("shown alternately"), "the page does not say how the narrative was searched");
  // the benchmark setting: the same narrative restricted to statutes, as the gold label of a fact-pattern query does
  const scoped = await (await fetch(BASE + "/api/retrieve", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ question: NARRATIVE, doc_types: ["statute"] }) })).json();
  expect(scoped.passages.length === 5 && scoped.passages.every(x => x.chunk_id.startsWith("statute::")), "the statute scope returned something else");
  return `${order.slice(0, 5).join(", ")}; 5 provisions with the statute scope`;
});
check("counsel: with the model failing, the reason and the passages are shown", async () => {
  const chat = u => isApi(u) && u.pathname.endsWith("/chat");
  await page.route(chat, fulfil({ answer: "No written answer is available because the language model is unavailable right now. The closest passages are quoted below.\n\n> Every information relating to the commission of a cognizable offence ... [1]", translated: null, search_query: "Is an FIR mandatory?", followups: [],
    passages: [{ rank: 1, citation: "Bharatiya Nagarik Suraksha Sanhita, 2023 s.173", text: "Every information relating to the commission of a cognizable offence, irrespective of the area where the offence is committed, may be given orally.", sources: ["faiss", "bm25"], score: 2.1, doc_id: "statute::bharatiya-nagarik-suraksha-sanhita-2023::173", used: true }],
    timings_ms: { total: 900 }, model: "extractive", coverage: "ok", general_note: false, degraded: { reason: "The language model did not answer (it may be overloaded or out of quota), so the answer quotes the retrieved passages." } }));
  try {
    await go("/app/counsel?q=" + encodeURIComponent("Is registration of an FIR mandatory?"));
    await page.getByText("The language model was unavailable").waitFor({ timeout: 15000 });
    await page.locator("main").getByText("Bharatiya Nagarik Suraksha Sanhita, 2023 s.173").first().waitFor({ timeout: 15000 }).catch(() => {});   // the sources open once the answer has finished typing
    const text = await main();
    expect(text.includes("it may be overloaded or out of quota"), "degraded.reason is not shown");
    expect(text.includes("Bharatiya Nagarik Suraksha Sanhita, 2023 s.173"), "the passages are not open");
    expect(!/sentences cite a passage/.test(text), "a citation count is shown for an answer the model did not write");
  } finally { await page.unroute(chat); }
});
check("law updates: pending proposals are listed, collapsed, with counts", async () => {
  const r = await fetch(BASE + "/api/updates/pending");
  if (r.status === 404) return "skipped: this API has no /updates/pending";
  const pend = await r.json();
  await goFor("/app/updates", "updates/pending", 1000);
  const sec = page.locator("main section").filter({ has: page.getByRole("heading", { name: "Waiting for approval" }) });
  if (!pend.length) { expect((await sec.innerText()).includes("Nothing is waiting"), "no empty state"); return "none pending"; }
  const total = pend.reduce((a, x) => a + x.provisions, 0);
  expect((await sec.innerText()).includes(`${pend.length} proposal`) && (await sec.innerText()).includes(`${n(total)} sections`), "the counts are not stated");
  const rows = sec.locator("ul > li"); expect(await rows.count() === Math.min(8, pend.length), `expected ${Math.min(8, pend.length)} rows at first, found ${await rows.count()}`);
  if (pend.length > 8) { await sec.getByRole("button", { name: /Show the other/ }).click(); expect(await rows.count() === pend.length, "not every proposal is listed after Show"); }
  const big = pend.reduce((a, x) => (x.sections.length > a.sections.length ? x : a));
  await sec.getByRole("button", { name: big.title }).click(); await page.waitForTimeout(300);
  const secRows = await rows.filter({ hasText: big.title }).locator("tbody tr").count();
  expect(secRows === Math.min(40, big.sections.length), `the largest proposal shows ${secRows} section rows`);
  return `${pend.length} proposals, ${total} sections; largest ${big.sections.length} sections shows ${secRows}`;
});

// ---------------------------------------------------------------------------------------------- run
let failed = 0, skipped = 0;
for (const c of checks) {
  if (ONLY && !c.name.toLowerCase().includes(ONLY)) continue;
  if (c.llm && !LLM) { skipped++; continue; }
  problems.length = 0; const t = Date.now(); let note = "", err = "";
  try { note = (await c.fn()) || ""; } catch (e) { err = String(e.message || e).split("\n")[0].slice(0, 260); }
  if (!err && problems.length) err = problems.slice(0, 3).join(" | ");
  if (err) failed++;
  console.log(`${err ? "FAIL" : "ok  "}  ${c.name}${note ? "  (" + note + ")" : ""}${err ? "\n      " + err : ""}  [${((Date.now() - t) / 1000).toFixed(1)}s]`);
}
await browser.close();
console.log(`\n${failed ? failed + " failed" : "all passed"}${skipped ? `; ${skipped} model-backed checks skipped (run with --llm)` : ""}`);
process.exit(failed ? 1 : 0);
