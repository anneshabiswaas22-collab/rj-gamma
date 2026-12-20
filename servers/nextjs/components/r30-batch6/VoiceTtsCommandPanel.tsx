"use client";

import React, { useCallback, useEffect, useState } from "react";

export interface VoiceTtsCommandPanelProps {
  authToken?: string;
  apiKey?: string;
  baseUrl?: string;
}

interface AudioChunkInfo {
  id: string;
  chunk_index: number;
  vad_speech_detected: boolean;
  byte_length: number;
  chunk_sha256: string;
}

interface VoiceCommandResult {
  transcript: string;
  normalized_transcript: string;
  intent: string;
  recognized: boolean;
  confidence: number;
  parameters: Record<string, string | number | boolean>;
  locale: string;
}

interface VoiceTtsSession {
  session_id: string;
  tenant_id: string;
  status: string;
  version: number;
  locale: string;
  voice_id: string;
  script_text: string;
  vad_threshold: number;
  duration_ms: number;
  audio_sha256: string;
  degraded_fallback_used: boolean;
  chunk_count: number;
  speech_chunk_count: number;
  chunks?: AudioChunkInfo[];
  ttfa_ms?: number;
  ttfa_sla_ok?: boolean;
  checksum_valid?: boolean;
  command?: VoiceCommandResult;
}

const API_PATH = "/api/v2/rj_gamma/r02-multilingual-tts-r10-voice-command-mode";
const SUPPORTED_LOCALES = ["en-US", "es-ES", "hi-IN", "ja-JP", "de-DE", "fr-FR"] as const;

function getErrorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "message" in body) {
    const msg = (body as { message: unknown }).message;
    if (typeof msg === "string" && msg.length > 0) return msg;
  }
  return fallback;
}

function extractSessions(payload: unknown): VoiceTtsSession[] {
  if (Array.isArray(payload)) return payload as VoiceTtsSession[];
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.items)) return obj.items as VoiceTtsSession[];
  }
  return [];
}

function resolveEndpoint(baseUrl: string): string {
  const trimmed = baseUrl.trim().replace(/\/+$/, "");
  if (!trimmed) return API_PATH;
  if (trimmed.endsWith(API_PATH)) return trimmed;
  return `${trimmed}${API_PATH}`;
}

export function VoiceTtsCommandPanel({
  authToken,
  apiKey,
  baseUrl = "",
}: VoiceTtsCommandPanelProps) {
  const endpoint = resolveEndpoint(baseUrl);

  const [locale, setLocale] = useState<string>("en-US");
  const [voiceId, setVoiceId] = useState<string>("aria-neural");
  const [scriptText, setScriptText] = useState<string>(
    "Welcome to the quarterly presentation. Let us review our key metrics."
  );
  const [vadThreshold, setVadThreshold] = useState<string>("0.05");
  const [transcript, setTranscript] = useState<string>("next slide");

  const [sessions, setSessions] = useState<VoiceTtsSession[]>([]);
  const [selectedSession, setSelectedSession] = useState<VoiceTtsSession | null>(null);
  const [lastCommand, setLastCommand] = useState<VoiceCommandResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  const buildHeaders = useCallback(
    (includeIdem: boolean, includeContentType = true): Record<string, string> => {
      const headers: Record<string, string> = {};
      if (includeContentType) headers["Content-Type"] = "application/json";
      if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
      if (apiKey) headers["X-API-Key"] = apiKey;
      if (includeIdem) {
        headers["Idempotency-Key"] = `f29-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      }
      return headers;
    },
    [authToken, apiKey]
  );

  const loadSessions = useCallback(async (): Promise<void> => {
    if (!authToken && !apiKey) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(endpoint, {
        method: "GET",
        credentials: "include",
        headers: buildHeaders(false, false),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Load failed (${res.status})`));
        return;
      }
      const list = extractSessions(body);
      setSessions(list);
      if (list.length > 0) {
        setSelectedSession((prev) => prev ?? list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  }, [apiKey, authToken, buildHeaders, endpoint]);

  useEffect(() => {
    if (authToken || apiKey) {
      void loadSessions();
    }
  }, [authToken, apiKey, loadSessions]);

  const handleCreate = async (e: React.FormEvent<HTMLFormElement>): Promise<void> => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const parsedVad = Number.parseFloat(vadThreshold);
      const res = await fetch(endpoint, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(true),
        body: JSON.stringify({
          locale,
          voice_id: voiceId,
          script_text: scriptText,
          vad_threshold: Number.isFinite(parsedVad) ? parsedVad : 0.05,
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Create failed (${res.status})`));
        return;
      }
      const created = body as VoiceTtsSession;
      setSelectedSession(created);
      setSessions((prev) => [
        created,
        ...prev.filter((item) => item.session_id !== created.session_id),
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleUpdate = async (): Promise<void> => {
    if (!selectedSession) return;
    setLoading(true);
    setError(null);
    try {
      const parsedVad = Number.parseFloat(vadThreshold);
      const res = await fetch(`${endpoint}/${selectedSession.session_id}`, {
        method: "PATCH",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          expected_version: selectedSession.version,
          locale,
          voice_id: voiceId,
          script_text: scriptText,
          vad_threshold: Number.isFinite(parsedVad) ? parsedVad : 0.05,
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Update failed (${res.status})`));
        return;
      }
      const updated = body as VoiceTtsSession;
      setSelectedSession(updated);
      setSessions((prev) =>
        prev.map((item) => (item.session_id === updated.session_id ? updated : item))
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleRunVoiceCommand = async (): Promise<void> => {
    if (!selectedSession) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${endpoint}/${selectedSession.session_id}/voice-command`, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(false),
        body: JSON.stringify({
          transcript,
          locale,
        }),
      });
      const body: unknown = await res.json();
      if (!res.ok) {
        setError(getErrorMessage(body, `Voice command failed (${res.status})`));
        return;
      }
      const updated = body as VoiceTtsSession;
      setSelectedSession(updated);
      if (updated.command) {
        setLastCommand(updated.command);
      }
      setSessions((prev) =>
        prev.map((item) => (item.session_id === updated.session_id ? updated : item))
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDownloadWav = async (): Promise<void> => {
    if (!selectedSession) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${endpoint}/${selectedSession.session_id}/audio`, {
        method: "GET",
        credentials: "include",
        headers: buildHeaders(false, false),
      });
      if (!res.ok) {
        setError(`Audio download failed (${res.status})`);
        return;
      }
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = `voice-${selectedSession.session_id}.wav`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(objectUrl);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (): Promise<void> => {
    if (!selectedSession) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${endpoint}/${selectedSession.session_id}`, {
        method: "DELETE",
        credentials: "include",
        headers: buildHeaders(false, false),
      });
      if (!res.ok) {
        const body: unknown = await res.json();
        setError(getErrorMessage(body, `Delete failed (${res.status})`));
        return;
      }
      const deletedId = selectedSession.session_id;
      setSessions((prev) => prev.filter((item) => item.session_id !== deletedId));
      setSelectedSession(null);
      setLastCommand(null);
      await loadSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-labelledby="r30-f29-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <h2 id="r30-f29-heading" className="text-lg font-semibold text-slate-900">
        R30-F29: Multilingual TTS &amp; Voice Command Mode
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic RIFF/WAVE PCM16 synthesis, Silero-style energy VAD segmentation, and
        multilingual voice command intent parsing.
      </p>

      <form onSubmit={handleCreate} className="mt-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="f29-locale" className="block text-xs font-medium text-slate-700">
              Locale
            </label>
            <select
              id="f29-locale"
              value={locale}
              onChange={(e) => setLocale(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            >
              {SUPPORTED_LOCALES.map((loc) => (
                <option key={loc} value={loc}>
                  {loc}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="f29-voice-id" className="block text-xs font-medium text-slate-700">
              Voice ID
            </label>
            <input
              id="f29-voice-id"
              value={voiceId}
              onChange={(e) => setVoiceId(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="f29-vad" className="block text-xs font-medium text-slate-700">
              VAD Threshold
            </label>
            <input
              id="f29-vad"
              value={vadThreshold}
              onChange={(e) => setVadThreshold(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 font-mono text-sm"
            />
          </div>
          <div>
            <label htmlFor="f29-transcript" className="block text-xs font-medium text-slate-700">
              Voice Command Transcript
            </label>
            <input
              id="f29-transcript"
              value={transcript}
              onChange={(e) => setTranscript(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </div>
        </div>

        <div>
          <label htmlFor="f29-script" className="block text-xs font-medium text-slate-700">
            Narration Script
          </label>
          <textarea
            id="f29-script"
            rows={2}
            value={scriptText}
            onChange={(e) => setScriptText(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm"
          />
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {loading ? "Working..." : "Create Voice Session"}
          </button>
          {(authToken || apiKey) && (
            <button
              type="button"
              onClick={() => void loadSessions()}
              disabled={loading}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Refresh ({sessions.length})
            </button>
          )}
          {selectedSession && (
            <>
              <button
                type="button"
                onClick={() => void handleUpdate()}
                disabled={loading}
                className="rounded-md border border-amber-500 px-3 py-2 text-sm font-medium text-amber-700"
              >
                Update (v{selectedSession.version})
              </button>
              <button
                type="button"
                onClick={() => void handleRunVoiceCommand()}
                disabled={loading}
                className="rounded-md border border-emerald-600 px-3 py-2 text-sm font-medium text-emerald-700"
              >
                Run Voice Command
              </button>
              <button
                type="button"
                onClick={() => void handleDownloadWav()}
                disabled={loading}
                className="rounded-md border border-sky-600 px-3 py-2 text-sm font-medium text-sky-700"
              >
                Download WAV
              </button>
              <button
                type="button"
                onClick={() => void handleDelete()}
                disabled={loading}
                className="rounded-md border border-rose-500 px-3 py-2 text-sm font-medium text-rose-700"
              >
                Delete Session
              </button>
            </>
          )}
        </div>
      </form>

      {error && (
        <div
          role="alert"
          className="mt-3 rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800"
        >
          {error}
        </div>
      )}

      {sessions.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {sessions.map((item) => (
            <button
              key={item.session_id}
              type="button"
              onClick={() => {
                setSelectedSession(item);
                setLocale(item.locale);
                setVoiceId(item.voice_id);
                setScriptText(item.script_text);
                setVadThreshold(String(item.vad_threshold));
              }}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                selectedSession?.session_id === item.session_id
                  ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {item.locale} · {item.voice_id} ({item.status} v{item.version})
            </button>
          ))}
        </div>
      )}

      {selectedSession && (
        <div className="mt-4 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">
          <div className="font-medium text-slate-900">
            {selectedSession.session_id} — {selectedSession.locale} ({selectedSession.status}) v
            {selectedSession.version}
          </div>
          <div className="break-all font-mono text-xs text-slate-600">
            WAV SHA-256: {selectedSession.audio_sha256} | Duration: {selectedSession.duration_ms}ms |
            Chunks: {selectedSession.speech_chunk_count}/{selectedSession.chunk_count} speech
          </div>
          {typeof selectedSession.ttfa_ms === "number" && (
            <div className="text-xs text-slate-600">
              TTFA: {selectedSession.ttfa_ms}ms (
              {selectedSession.ttfa_sla_ok ? "SLA OK (<220ms)" : "SLA BREACH"})
            </div>
          )}
          {lastCommand && (
            <div className="rounded-md border border-emerald-200 bg-emerald-50 p-2 text-xs text-emerald-900">
              Last Command: <strong>{lastCommand.intent}</strong> (confidence{" "}
              {Math.round(lastCommand.confidence * 100)}%) — &ldquo;{lastCommand.transcript}&rdquo;
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default VoiceTtsCommandPanel;
