"use client";

// Voice input: record a short clip in the browser, transcribe it with Whisper
// (POST /transcriptions), and hand the text back. Nothing runs until the user
// presses Run, so a misheard word never starts agents on its own.

import { useEffect, useRef, useState } from "react";

import { useApi, useSession } from "@/lib/session";
import { cx } from "./ui";

type State = "idle" | "recording" | "transcribing";

// Loudness (RMS, 0–1) a recording must reach at least once to count as speech.
// Below it, it's silence: nothing is uploaded (Whisper would invent "Thank you.").
const SPEECH_LEVEL = 0.02;

function pickMimeType(): string {
  for (const type of ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"]) {
    if (typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported(type)) return type;
  }
  return "";
}

export function VoiceInput({ onText }: { onText: (text: string) => void }) {
  const { request } = useSession();
  const { data: config } = useApi<{ enabled: boolean; max_seconds: number }>("/transcriptions/config");
  const [state, setState] = useState<State>("idle");
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [level, setLevel] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  // Stop the microphone if the page goes away mid-recording.
  useEffect(() => () => recorder.current?.stream.getTracks().forEach((t) => t.stop()), []);

  if (!config?.enabled || typeof MediaRecorder === "undefined") return null;
  const maxSeconds = config.max_seconds;

  async function start() {
    setError(null);
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      setError("Microphone access was blocked. Allow it in the browser to use voice input.");
      return;
    }
    const mimeType = pickMimeType();
    const chunks: Blob[] = [];
    const rec = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    // Measure loudness while recording: for the level meter and the silence check.
    const audio = new AudioContext();
    // Browsers may create it suspended (autoplay rules): resume, and only trust the
    // level check if it's actually running; otherwise the server's check still applies.
    await audio.resume().catch(() => undefined);
    const measuring = audio.state === "running";
    const analyser = audio.createAnalyser();
    analyser.fftSize = 1024;
    audio.createMediaStreamSource(stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    let peak = 0;
    const meter = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      const rms = Math.sqrt(samples.reduce((sum, x) => sum + x * x, 0) / samples.length);
      peak = Math.max(peak, rms);
      setLevel(rms);
    }, 100);
    rec.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      clearInterval(meter);
      void audio.close();
      setLevel(0);
      if (timer.current) clearInterval(timer.current);
      if (measuring && peak < SPEECH_LEVEL) {
        setState("idle");
        setError("Nothing was heard. Check your microphone and try again.");
        return;
      }
      const type = (rec.mimeType || "audio/webm").split(";")[0];
      const blob = new Blob(chunks, { type });
      setState("transcribing");
      try {
        const form = new FormData();
        form.append("file", blob, `speech.${type.split("/")[1] ?? "webm"}`);
        const { text } = await request<{ text: string }>("/transcriptions", { method: "POST", body: form });
        if (text) onText(text);
        else setError("Nothing was heard. Try again a bit closer to the microphone.");
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setState("idle");
      }
    };
    recorder.current = rec;
    rec.start();
    setState("recording");
    setSeconds(0);
    timer.current = setInterval(() => {
      setSeconds((s) => {
        if (s + 1 >= maxSeconds && rec.state === "recording") rec.stop();
        return s + 1;
      });
    }, 1000);
  }

  function stop() {
    if (recorder.current?.state === "recording") recorder.current.stop();
  }

  return (
    <span className="flex items-center gap-2">
      {error && <span className="text-xs text-red-600">{error}</span>}
      {state === "recording" && (
        <span className="flex items-center gap-1.5 text-xs text-red-600 tabular-nums">
          <span className="size-2 animate-pulse rounded-full bg-red-500" />
          <span className="h-1.5 w-12 overflow-hidden rounded-full bg-slate-200" aria-label="Microphone level">
            <span className="block h-full bg-red-400 transition-[width]" style={{ width: `${Math.min(100, level * 600)}%` }} />
          </span>
          {seconds}s / {maxSeconds}s
        </span>
      )}
      {state === "transcribing" && <span className="text-xs text-slate-500">Transcribing…</span>}
      <button
        type="button"
        onClick={state === "recording" ? stop : start}
        disabled={state === "transcribing"}
        aria-label={state === "recording" ? "Stop recording" : "Speak your request"}
        title={state === "recording" ? "Stop" : "Speak your request (transcribed with Whisper)"}
        className={cx(
          "grid size-9 place-items-center rounded-lg border text-sm transition disabled:opacity-50",
          state === "recording"
            ? "border-red-300 bg-red-50 text-red-600"
            : "border-slate-300 bg-white text-slate-600 hover:bg-slate-50",
        )}
      >
        {state === "recording" ? (
          <span className="size-3 rounded-sm bg-red-500" />
        ) : (
          <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden>
            <rect x="9" y="3" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0M12 18v3" strokeLinecap="round" />
          </svg>
        )}
      </button>
    </span>
  );
}
