export type PolicyMode =
  | "IVR_DISABLED"
  | "ALLOWLIST_ONLY"
  | "ACCEPT_ALL"
  | "ACCEPT_ALL_EXCEPT_BLOCKLIST";

export interface CallerEntry {
  label: string;
  e164: string;
}

export interface CallerPolicy {
  mode: PolicyMode;
  route_unknown_callers: boolean;
  allowlist: CallerEntry[];
  blocklist: CallerEntry[];
}

export interface WeeklyWindow {
  weekday: number;
  start: string;
  end: string;
}

export interface ScheduleException {
  date: string;
  state: "open" | "closed" | "holiday";
}

export interface Schedule {
  id: string;
  name: string;
  timezone: string;
  weekly: WeeklyWindow[];
  exceptions: ScheduleException[];
}

export interface PlayPromptBlock {
  block_id: string;
  type: "play_prompt";
  prompt_id: string | null;
  next: FlowBlock | null;
}

export interface RecordMessageBlock {
  block_id: string;
  type: "record_message";
  next: FlowBlock | null;
  on_unavailable: FlowBlock | null;
}

export interface ExternalCallBlock {
  block_id: string;
  type: "external_call";
  phone_number: string;
  answer_timeout_seconds: number;
  next: FlowBlock | null;
  on_not_connected: FlowBlock | null;
  on_system_failure: FlowBlock | null;
}

export interface DigitBranch {
  branch_id: string;
  digit: string;
  root: FlowBlock | null;
}

export interface CollectDigitBlock {
  block_id: string;
  type: "collect_digit";
  prompt_id: string | null;
  allow_prompt_barge_in?: boolean;
  timeout_ms: number;
  maximum_attempts: number;
  maximum_menu_returns: number;
  branches: DigitBranch[];
  on_timeout: FlowBlock | null;
  on_invalid: FlowBlock | null;
  on_return_limit: FlowBlock | null;
}

export interface ScheduleBranchBlock {
  block_id: string;
  type: "schedule_branch";
  schedule_id: string | null;
  on_open: FlowBlock | null;
  on_closed: FlowBlock | null;
  on_holiday: FlowBlock | null;
}

export interface ReturnToMenuBlock {
  block_id: string;
  type: "return_to_menu";
}

export interface EndCallBlock {
  block_id: string;
  type: "end_call";
}

export type FlowBlock =
  | PlayPromptBlock
  | RecordMessageBlock
  | ExternalCallBlock
  | CollectDigitBlock
  | ScheduleBranchBlock
  | ReturnToMenuBlock
  | EndCallBlock;

export interface FlowDefinition {
  root: FlowBlock | null;
}

export interface RecordingBehavior {
  maximum_duration_seconds: number;
  finish_key: string | null;
}

export interface FlowDocumentV3 {
  schema_version: 3;
  edit_version: number;
  caller_policy: CallerPolicy;
  schedules: Schedule[];
  recording_behavior: RecordingBehavior;
  flow: FlowDefinition;
}

export interface FlowDocumentV4 {
  schema_version: 4;
  edit_version: number;
  caller_policy: CallerPolicy;
  schedules: Schedule[];
  recording_behavior: RecordingBehavior;
  flow: FlowDefinition;
}

export type DraftConfiguration = FlowDocumentV4;

export interface Prompt {
  id: string;
  name: string;
  version: number;
  content_hash: string;
  size_bytes: number;
  duration_ms: number;
  created_at: string;
  used_by: string[];
  audio_url: string;
}

export interface Device {
  id: string;
  display_name: string;
  app_version: string;
  helper_version: string;
  desired_revision_id: number | null;
  active_revision_id: number | null;
  status: Record<string, unknown>;
  last_seen_at: string | null;
  enrolled_at: string;
  revoked_at: string | null;
}

export interface Revision {
  id: number;
  schema_version: number;
  manifest_sha256: string;
  signature_b64: string;
  source_revision_id: number | null;
  published_at: string;
  published_by: string;
}

export interface CallRecord {
  id: string;
  device_id: string;
  started_at: string;
  caller: string | null;
  caller_masked: string;
  /** Who really called, when the call came through a virtual line and its provider named the caller. */
  origin_caller?: string | null;
  /** Set only for calls that came through a virtual line; `caller` is then the line's own number. */
  caller_lookup_status?: "pending" | "matched" | "hidden" | "not_found" | "ambiguous" | null;
  policy_decision: string;
  revision_id: number | null;
  menu_path: string[];
  result: string;
  duration_seconds: number;
  ended_at?: string | null;
  cleanup_status?: "pending" | "complete" | "recovered" | "failed" | "unknown" | null;
  pending_session_audio_count?: number;
  events: Record<string, unknown>[];
  recording_count: number;
  pending_recording_count: number;
  session_audit?: SessionAudit | null;
  recordings?: Recording[];
}

export interface AuditRecord {
  actor: string;
  action: string;
  target: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface Overview {
  device: Device | null;
  active_revision: number | null;
  call_count: number;
  prompt_bytes: number;
  prompt_quota_bytes: number;
  recording_count: number;
  pending_recording_count: number;
  caller_policy: CallerPolicy;
}

export interface ValidationResult {
  valid: boolean;
  errors: string[];
}

export interface SimulationTraceStep {
  block_id: string;
  type: string;
  label: string;
  prompt_id?: string | null;
  event?: string | null;
}

export interface SimulationResult {
  status: "awaiting_input" | "awaiting_schedule" | "awaiting_recording" | "awaiting_external" | "complete" | "invalid";
  trace: SimulationTraceStep[];
  awaiting_block_id?: string | null;
  available_digits: string[];
  available_schedule_states?: Array<"open" | "closed" | "holiday">;
  available_recording_outcomes?: Array<"recorded" | "unavailable" | "hangup">;
  available_external_outcomes?: Array<"external_completed" | "external_not_connected" | "external_system_failure">;
  message?: string | null;
}

export interface FlowDiff {
  base_revision_id: number | null;
  legacy_base: boolean;
  added: number;
  removed: number;
  changed: number;
  changes: string[];
  caller_policy_changes: string[];
  schedule_changes: string[];
  recording_changes: string[];
  requires_policy_confirmation: boolean;
}

export interface RevisionDetail {
  revision: Revision;
  schema_version: number;
  flow: FlowDefinition | Record<string, unknown> | null;
  legacy: boolean;
}

export type RecordingStopReason = "finish_key" | "maximum_duration" | "caller_hangup" | "operator_hangup" | "recording_failure" | "session_complete" | "preempted" | "capture_failure" | "storage_full" | "interrupted" | "writer_failure" | "buffer_overrun" | "max_call_duration" | "completed";

export interface Recording {
  id: string;
  call_id: string;
  device_id: string;
  revision_id: number | null;
  block_id: string | null;
  sequence: number;
  kind?: "voicemail" | "conversation" | "session_audit";
  caller: string | null;
  caller_masked: string;
  /** Who really called, when the call came through a virtual line and its provider named the caller. */
  origin_caller?: string | null;
  /** Set only for calls that came through a virtual line; `caller` is then the line's own number. */
  caller_lookup_status?: "pending" | "matched" | "hidden" | "not_found" | "ambiguous" | null;
  operator_masked?: string | null;
  segment_count?: number | null;
  captured_at: string;
  duration_ms: number;
  stop_reason: RecordingStopReason;
  status: "uploading" | "processing" | "ready" | "failed" | "deleted";
  partial?: boolean;
  source_format?: string;
  processing_error?: string | null;
  processing_state?: string | null;
  upload_offset?: number | null;
  source_size_bytes?: number | null;
  listened_at: string | null;
  deleted_at: string | null;
  playback_url: string | null;
  download_url: string | null;
}

export interface RecordingList {
  items: Recording[];
  page: number;
  page_size: number;
  total: number;
}

export interface RecordingSettings {
  mode: "automatic" | "manual";
  days: number;
  quota_bytes: number;
  used_bytes: number;
  pending_count: number;
  updated_at: string;
  updated_by: string;
}

export type NtfyPriority = "min" | "low" | "default" | "high" | "max";

export interface NtfyEventBase {
  /** Push delivery through ntfy. */
  enabled: boolean;
  /** Email delivery through SMTP. */
  email: boolean;
  priority: NtfyPriority;
}

export interface NtfyCallerEvent extends NtfyEventBase {
  include_masked_caller: boolean;
}

export interface NtfyExternalCallEvent extends NtfyCallerEvent {
  not_connected: boolean;
  system_failure: boolean;
}

export interface NtfyStorageEvent extends NtfyEventBase {
  warn_at_quota_percent: number;
}

export interface NtfyOfflineEvent extends NtfyEventBase {
  idle_timeout_minutes: number;
  in_call_timeout_minutes: number;
  notify_when_recovered: boolean;
}

export interface NtfyEvents {
  voicemail_ready: NtfyCallerEvent;
  conversation_ready: NtfyCallerEvent;
  ivr_session_failed: NtfyCallerEvent;
  external_call_failed: NtfyExternalCallEvent;
  revision_activation_failed: NtfyEventBase;
  storage_full: NtfyStorageEvent;
  tablet_offline: NtfyOfflineEvent;
  ivr_session_completed: NtfyCallerEvent;
  stock_dialer_routing: NtfyCallerEvent;
}

export interface NtfySettings {
  enabled: boolean;
  server_url: string;
  topic: string;
  token_configured: boolean;
  events: NtfyEvents;
  updated_at: string;
  updated_by: string;
}

export interface CallerLookupSettings {
  enabled: boolean;
  lines: string[];
  token_configured: boolean;
  counts: { pending: number; matched: number; hidden: number; not_found: number; ambiguous: number };
  last_check_at: string | null;
  last_check_status: "ok" | "token_rejected" | "unreachable" | "unexpected" | "incomplete" | null;
  updated_at: string;
  updated_by: string;
}

export interface CallerLookupSettingsRequest {
  enabled: boolean;
  lines: string[];
  token?: string | null;
}

export type SmtpSecurity = "starttls" | "ssl";

export interface EmailSettings {
  enabled: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_security: SmtpSecurity;
  smtp_username: string;
  password_configured: boolean;
  from_address: string;
  from_name: string;
  recipients: string[];
  updated_at: string;
  updated_by: string;
}

export interface EmailSettingsRequest {
  enabled: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_security: SmtpSecurity;
  smtp_username: string;
  /** null keeps the stored password. */
  smtp_password: string | null;
  from_address: string;
  from_name: string;
  recipients: string[];
}

export interface SessionAuditEvent {
  offset_ms: number;
  type: "answered" | "prompt" | "digit" | "timeout" | "invalid" | "schedule" | "return" | "voicemail" | "external_call" | "ended" | "gap";
  block_id?: string | null;
  detail?: string;
}

export interface SessionAudit {
  recording_id?: string | null;
  policy_version: number;
  state: "disabled" | "pending_upload" | "unavailable" | Recording["status"];
  captured_at?: string | null;
  duration_ms: number;
  partial: boolean;
  stop_reason: string;
  events?: SessionAuditEvent[];
  recording?: Recording;
}

export interface SessionAuditSettings {
  document: { kind: "session_audit_policy"; version: number; enabled: boolean; local_quota_bytes: number };
  sha256: string;
  signature_b64: string;
  server_quota_bytes: number;
  devices: Array<{ id: string; name: string; capable: boolean; applied_version: number; enabled: boolean; spool_bytes: number; spool_count: number; last_error: string | null }>;
}

export interface CallSafetySettings {
  document: { kind: "call_safety_policy"; schema_version: 1; version: number; maximum_call_duration_seconds: number };
  sha256: string;
  signature_b64: string;
  devices: Array<{ id: string; name: string; capable: boolean; applied_version: number | null; maximum_call_duration_seconds: number | null; last_error: string | null }>;
}
export type DisplaySettings = {
  timezone: string;
  date_calendar: "gregorian" | "persian";
};
