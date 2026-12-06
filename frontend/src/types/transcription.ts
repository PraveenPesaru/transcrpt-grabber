export type ConnectionStatus = "Disconnected" | "Connecting" | "Connected" | "Error";

export type CaptureStatus = "Not Listening" | "Listening" | "Stopping";

export interface TranscriptSegment {
  segmentId: string;
  startTime: number;
  endTime: number;
  text: string;
  isFinal: boolean;
  speaker?: string | null;
  timestampLabel?: string | null;
  hasTimestamp?: boolean;
  language?: string | null;
}

export type LiveEngine = "moonshine" | "openai" | "faster_whisper";

export type TranscriptionMode = "grab" | "live";

export type ExportFormat = "txt" | "vtt" | "srt" | "json";

export interface EngineStatus {
  available: boolean;
  model_name: string;
  error?: string | null;
}

export interface ClientConfig {
  engine?: LiveEngine | string;
  sample_rate: number;
  chunk_interval_ms: number;
  audio_format: "pcm_s16le" | "pcm_f32le";
  channels: number;
  model_name: string;
  language: string | null;
  max_queue_size: number;
  available_engines?: Record<string, EngineStatus>;
}

export interface TeamsTabInfo {
  id: number;
  title: string;
  url: string;
  active?: boolean;
  windowId?: number;
}

export interface TeamsTabInspection {
  ok: boolean;
  tabId?: number;
  tabTitle?: string;
  url?: string;
  hasTranscriptContainer: boolean;
  entryCountEstimate: number;
  meetingTitle?: string;
  message?: string;
  error?: string;
}

export interface ExtractedTranscriptEntry {
  speaker: string | null;
  timestamp: string | null;
  text: string;
  startTime?: number;
  endTime?: number;
}

export interface ExtractedTranscriptResult {
  ok: boolean;
  entries: ExtractedTranscriptEntry[];
  completed: boolean;
  partialReason?: string | null;
  totalCollected: number;
  meetingTitle: string;
  extractedAt: string;
  sourceUrl: string;
  tabId?: number;
  tabTitle?: string;
  error?: string;
}

export interface SpeakerStats {
  speaker: string;
  turn_count: number;
  word_count: number;
  share_percent: number;
}

export interface KeytermMatch {
  term: string;
  count: number;
}

export interface TranscriptAnalysisResult {
  meeting_title?: string | null;
  source: string;
  total_entries: number;
  total_words: number;
  unique_speakers: number;
  speakers: SpeakerStats[];
  matched_keyterms: KeytermMatch[];
  action_items: string[];
  questions_asked: number;
  summary: string;
}

export interface SessionStartedMessage {
  type: "session_started";
  session_id: string;
  sample_rate: number;
  chunk_interval_ms: number;
  accepted_formats: string[];
}

export interface TranscriptUpdateMessage {
  type: "transcript_partial" | "transcript_final";
  session_id: string;
  segment_id: string;
  start_time: number;
  end_time: number;
  text: string;
  is_final: boolean;
  language?: string | null;
  processing_ms?: number;
  latency_ms?: number;
  queue_depth?: number;
}

export interface SessionStoppingMessage {
  type: "session_stopping";
  session_id: string;
  pending_chunks: number;
}

export interface SessionCompletedMessage {
  type: "session_completed";
  session_id: string;
  total_audio_seconds: number;
  total_segments: number;
}

export interface ServerErrorMessage {
  type: "error";
  session_id?: string;
  code: string;
  message: string;
  recoverable: boolean;
}

export type ServerMessage =
  | SessionStartedMessage
  | TranscriptUpdateMessage
  | SessionStoppingMessage
  | SessionCompletedMessage
  | ServerErrorMessage;
