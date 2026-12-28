/**
 * Seamless Live Voice Engine for the ORX Boardroom.
 * - Sentence-chunked TTS playback queue (zero audio chopping/overlap).
 * - Per-sentence Arabic (ar-*) vs English (en-*) voice auto-selection.
 * - Instant barge-in cancellation on mic start or Stop Speaking.
 * - Web Speech API STT (ar-EG / en-US toggle) with graceful fallback.
 */

export interface SpeechChunk {
  persona: string;
  text: string;
  lang: "ar" | "en";
}

export interface VoiceEngineCallbacks {
  onSpeakState?: (persona: string | null, caption: string) => void;
  onListeningChange?: (listening: boolean) => void;
  onMicLevel?: (level: number) => void;
}

const ARABIC_CHAR_RE = /[\u0600-\u06FF]/;
const CHUNK_SPLIT_RE = /(?<=[.!?؟،\n])\s+/;

export function detectChunkLang(chunk: string): "ar" | "en" {
  return ARABIC_CHAR_RE.test(chunk) ? "ar" : "en";
}

export function splitIntoSpeechChunks(text: string): string[] {
  const normalized = (text || "").replace(/\r\n/g, "\n").trim();
  if (!normalized) return [];
  const rawParts = normalized
    .split(CHUNK_SPLIT_RE)
    .flatMap((part) => part.split("\n"))
    .map((part) => part.replace(/\s+/g, " ").trim())
    .filter(Boolean);

  // Merge ultra-short fragments so speech flows naturally without clipping.
  const chunks: string[] = [];
  for (const part of rawParts) {
    if (chunks.length > 0 && chunks[chunks.length - 1].length < 28 && chunks[chunks.length - 1].length + part.length < 180) {
      chunks[chunks.length - 1] = `${chunks[chunks.length - 1]} ${part}`;
    } else if (part.length > 220) {
      // Soft-wrap very long sentences on spaces around 180 chars.
      let remaining = part;
      while (remaining.length > 200) {
        const cut = remaining.lastIndexOf(" ", 190);
        const idx = cut > 40 ? cut : 190;
        chunks.push(remaining.slice(0, idx).trim());
        remaining = remaining.slice(idx).trim();
      }
      if (remaining) chunks.push(remaining);
    } else {
      chunks.push(part);
    }
  }
  return chunks;
}

interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<{
    isFinal: boolean;
    0: { transcript: string };
  }>;
}

function getSpeechRecognitionCtor(): (new () => SpeechRecognitionLike) | null {
  if (typeof window === "undefined") return null;
  const win = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  return win.SpeechRecognition ?? win.webkitSpeechRecognition ?? null;
}

export class BoardroomVoiceEngine {
  private queue: SpeechChunk[] = [];
  private speaking = false;
  private muted = false;
  private generation = 0;
  private recognition: SpeechRecognitionLike | null = null;
  private listening = false;
  private callbacks: VoiceEngineCallbacks;

  constructor(callbacks: VoiceEngineCallbacks = {}) {
    this.callbacks = callbacks;
  }

  public setCallbacks(callbacks: VoiceEngineCallbacks) {
    this.callbacks = callbacks;
  }

  public setMuted(muted: boolean) {
    this.muted = muted;
    if (muted) this.interrupt();
  }

  public isMuted(): boolean {
    return this.muted;
  }

  public supportsSpeechSynthesis(): boolean {
    return typeof window !== "undefined" && "speechSynthesis" in window && typeof SpeechSynthesisUtterance !== "undefined";
  }

  public supportsSpeechRecognition(): boolean {
    return getSpeechRecognitionCtor() !== null;
  }

  private pickVoice(lang: "ar" | "en"): SpeechSynthesisVoice | null {
    if (!this.supportsSpeechSynthesis()) return null;
    const voices = window.speechSynthesis.getVoices();
    if (!voices.length) return null;
    const prefix = lang === "ar" ? "ar" : "en";
    const exact = voices.find((v) => v.lang.toLowerCase().startsWith(lang === "ar" ? "ar-eg" : "en-us"));
    if (exact) return exact;
    return voices.find((v) => v.lang.toLowerCase().startsWith(prefix)) ?? null;
  }

  public speak(persona: string, text: string) {
    const chunks = splitIntoSpeechChunks(text);
    if (!chunks.length) return;
    if (this.muted || !this.supportsSpeechSynthesis()) {
      // Still emit caption pulse briefly so CC bar remains truthful even if muted.
      this.callbacks.onSpeakState?.(persona, chunks[0]);
      window.setTimeout(() => {
        if (!this.speaking && this.queue.length === 0) {
          this.callbacks.onSpeakState?.(null, "");
        }
      }, 2200);
      return;
    }
    for (const chunk of chunks) {
      this.queue.push({ persona, text: chunk, lang: detectChunkLang(chunk) });
    }
    if (!this.speaking) {
      void this.pump(this.generation);
    }
  }

  private pump(gen: number) {
    if (gen !== this.generation || this.muted || !this.supportsSpeechSynthesis()) {
      this.speaking = false;
      this.callbacks.onSpeakState?.(null, "");
      return;
    }
    const next = this.queue.shift();
    if (!next) {
      this.speaking = false;
      this.callbacks.onSpeakState?.(null, "");
      return;
    }
    this.speaking = true;
    this.callbacks.onSpeakState?.(next.persona, next.text);
    try {
      const utterance = new SpeechSynthesisUtterance(next.text);
      utterance.lang = next.lang === "ar" ? "ar-EG" : "en-US";
      utterance.rate = next.lang === "ar" ? 1.0 : 1.04;
      const voice = this.pickVoice(next.lang);
      if (voice) utterance.voice = voice;
      const done = () => {
        if (gen !== this.generation) return;
        this.pump(gen);
      };
      utterance.onend = done;
      utterance.onerror = done;
      window.speechSynthesis.speak(utterance);
    } catch {
      this.speaking = false;
      this.callbacks.onSpeakState?.(null, "");
    }
  }

  public interrupt() {
    this.generation += 1;
    this.queue = [];
    this.speaking = false;
    if (this.supportsSpeechSynthesis()) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        /* ignore */
      }
    }
    this.callbacks.onSpeakState?.(null, "");
  }

  public startListening(
    lang: string,
    onInterim: (text: string) => void,
    onFinal: (text: string) => void,
    onError: (message: string) => void,
  ): boolean {
    // Barge-in immediately cancels any active TTS before opening STT.
    this.interrupt();
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      onError("Live speech recognition is unavailable in this browser. Use text input or Groq Whisper recording.");
      return false;
    }
    if (this.listening) {
      this.stopListening();
      return false;
    }
    try {
      const rec = new Ctor();
      rec.lang = lang || "en-US";
      rec.continuous = false;
      rec.interimResults = true;
      rec.onresult = (event) => {
        let interim = "";
        let finalText = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const item = event.results[i];
          const chunk = item[0]?.transcript ?? "";
          if (item.isFinal) finalText += chunk;
          else interim += chunk;
        }
        if (interim.trim()) {
          this.callbacks.onMicLevel?.(0.75);
          onInterim(interim.trim());
        }
        if (finalText.trim()) {
          onFinal(finalText.trim());
        }
      };
      rec.onerror = (event) => {
        const code = event.error || "unknown";
        if (code !== "aborted" && code !== "no-speech") {
          onError(`Voice input error: ${code}`);
        }
      };
      rec.onend = () => {
        this.listening = false;
        this.recognition = null;
        this.callbacks.onMicLevel?.(0);
        this.callbacks.onListeningChange?.(false);
      };
      this.recognition = rec;
      this.listening = true;
      this.callbacks.onListeningChange?.(true);
      this.callbacks.onMicLevel?.(0.4);
      rec.start();
      return true;
    } catch (err) {
      this.listening = false;
      this.recognition = null;
      this.callbacks.onListeningChange?.(false);
      onError(err instanceof Error ? err.message : "Could not start speech recognition");
      return false;
    }
  }

  public stopListening() {
    if (this.recognition) {
      try {
        this.recognition.stop();
      } catch {
        /* ignore */
      }
      this.recognition = null;
    }
    this.listening = false;
    this.callbacks.onMicLevel?.(0);
    this.callbacks.onListeningChange?.(false);
  }

  public destroy() {
    this.stopListening();
    this.interrupt();
  }
}
