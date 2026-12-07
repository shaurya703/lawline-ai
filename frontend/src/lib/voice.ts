import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "./store";
/**
 * Web Speech API wrappers: dictation (SpeechRecognition) and read-aloud (speechSynthesis).
 * Dictation is done by the browser's own speech service, which may send the audio to the browser vendor's servers
 * (Chrome sends it to Google), so it needs a network connection. Read-aloud uses the browser's
 * own voices, some of which are also network voices.
 * Every failure is reported with a toast: a blocked microphone otherwise looks like a button that does nothing.
 */
type RecError = { error?: string };
type Rec = { start(): void; stop(): void; abort(): void; lang: string; interimResults: boolean; continuous: boolean; onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null; onend: (() => void) | null; onerror: ((e: RecError) => void) | null };
type RecCtor = new () => Rec;
const Ctor = (): RecCtor | null => (globalThis as unknown as { SpeechRecognition?: RecCtor; webkitSpeechRecognition?: RecCtor }).SpeechRecognition ?? (globalThis as unknown as { webkitSpeechRecognition?: RecCtor }).webkitSpeechRecognition ?? null;
const REC_ERRORS: Record<string, string> = {
  "not-allowed": "Microphone access is blocked. Allow it for this site in the browser's settings, then try again.",
  "service-not-allowed": "This browser's speech service is not available here. Type the question instead.",
  "audio-capture": "No microphone was found.",
  network: "Dictation needs a network connection: the browser's speech service could not be reached.",
  "no-speech": "No speech was heard. Try again and speak after the microphone turns on.",
  "language-not-supported": "This browser cannot take dictation in this language.",
};
export function useDictation(onText: (t: string) => void, lang = "en-IN") {
  const [listening, setListening] = useState(false); const ref = useRef<Rec | null>(null); const supported = !!Ctor();
  const stop = useCallback(() => { ref.current?.stop(); setListening(false); }, []);
  const start = useCallback(() => {
    const C = Ctor(); if (!C) { toast("This browser does not offer speech recognition. Type the question instead.", "warn"); return; }
    const r = new C(); ref.current = r; r.lang = lang; r.interimResults = true; r.continuous = false;
    r.onresult = e => { const t = Array.from(e.results).map(x => x[0].transcript).join(" "); onText(t); };
    r.onend = () => setListening(false);
    r.onerror = e => { setListening(false); if (e?.error !== "aborted") toast(REC_ERRORS[e?.error ?? ""] ?? `Dictation stopped${e?.error ? ` (${e.error})` : ""}. Type the question instead.`, "err"); };
    try { r.start(); setListening(true); } catch { setListening(false); toast("Dictation could not start. Type the question instead.", "err"); }
  }, [onText, lang]);
  useEffect(() => () => ref.current?.abort(), []);
  return { supported, listening, start, stop, toggle: () => (listening ? stop() : start()) };
}
let current: SpeechSynthesisUtterance | null = null;
export function speak(text: string, lang = "en-IN", onEnd?: () => void) {
  if (!("speechSynthesis" in globalThis)) { toast("This browser cannot read text aloud.", "warn"); return false; }
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text.replace(/\[\d+(,\s*\d+)*\]/g, "").replace(/[*#_`]/g, "")); u.lang = lang; u.rate = 1.02;
  u.onend = () => { if (current === u) { current = null; onEnd?.(); } };   // ignore the event of an utterance that was replaced
  u.onerror = e => {
    if (current !== u) return;
    current = null; onEnd?.();
    // cancel() and a replacing utterance raise "interrupted" or "canceled"; those are not failures.
    if (e.error !== "interrupted" && e.error !== "canceled") toast(e.error === "language-unavailable" || e.error === "voice-unavailable" ? "The browser has no voice for this language." : "Read-aloud stopped because of a browser error.", "err");
  };
  current = u; speechSynthesis.speak(u); return true;
}
export const stopSpeaking = () => { current = null; if ("speechSynthesis" in globalThis) speechSynthesis.cancel(); };
