/** SSE event types received from the /chat endpoint. */
export interface ThoughtEvent {
  type: 'thought';
  node: string;
  message: string;
  group?: string;
  icon?: string;
}

export interface ContentEvent {
  type: 'content';
  node: string;
  content: string;
}

export interface FinalEvent {
  type: 'final';
  chat_id: string | number | null;
  message_id: string | null;
  ai_content: unknown;
  suggestive_actions?: SuggestiveAction[];
  conversation_title?: string | null;
  cancelled?: boolean;
  requires_function_selection?: boolean;
  function_required_reason?: string | null;
  function_hint?: string | null;
  function_candidates?: string[];
  selected_function?: string | null;
}

// ── Document export (decoupled from chat) ──

export type ExportFormat = 'pptx' | 'xlsx' | 'docx' | 'txt' | 'json';
export type ExportScope = 'message' | 'conversation';

export interface ExportRequestBody {
  user_id: string;
  format: ExportFormat;
  scope: ExportScope;
  content?: string;
  messages?: { role: 'user' | 'assistant'; content: string }[];
  template_file_id?: string;
  title?: string;
  preferred_language?: string;
}

export interface ExportResult {
  file_id: string;
  url: string;
  filename: string;
  extension: string;
  format: string;
  ios_note?: string | null;
}

export interface UploadTemplateResponse {
  template_file_id: string;
  extension: string;
  filename: string;
  size: number;
}

export interface DeepSearchEvent {
  type: 'deep_search';
  node: string;
  content: string;
  icon?: string;
}

/** Emitted by the backend supervisor announcing which agent it routed to. */
export interface RoutingDecisionEvent {
  type: 'routing_decision';
  /** UI agent key: 'rag' | 'lms' | 'expense' | 'scorecard' | 'respond' */
  agent: string;
  /** Raw backend node name (rag_graph, lms_agent, ...). */
  raw: string;
}

/** Chart.js-compatible spec emitted by agent format nodes (LMS/Expense/Scorecard). */
export interface ChartSpec {
  type: 'bar' | 'pie' | 'line' | 'doughnut';
  title?: string;
  data: {
    labels: string[];
    datasets: {
      label?: string;
      data: number[];
      backgroundColor?: string | string[];
      borderColor?: string | string[];
    }[];
  };
  options?: Record<string, unknown>;
}

export interface ChartEvent {
  type: 'chart';
  node: string;
  spec: ChartSpec;
}

export type SSEEvent =
  | ThoughtEvent
  | ContentEvent
  | DeepSearchEvent
  | RoutingDecisionEvent
  | ChartEvent
  | FinalEvent;

/** Suggestive action button from the Supervisor. */
export interface SuggestiveAction {
  short_title: string;
  description?: string;
}

/** Parsed citation entry. */
export interface Citation {
  indexes: number[];
  /** URL or document/source name. */
  source: string;
  /** Whether the source is a clickable URL. */
  isUrl: boolean;
}

/** Chain-of-thought step displayed in the thinking panel. */
export interface ThinkingStep {
  node: string;
  message: string;
  state: 'pending' | 'running' | 'done';
  group?: string;    // Grouping key for hierarchical display
  icon?: string;     // Material Icon name
}

/** Group container for hierarchical thinking step display. */
export interface StepGroup {
  key: string;       // group key (e.g., "understanding")
  label: string;     // display label (e.g., "Understanding query")
  icon: string;      // group-level icon
  summary: string;   // shown when collapsed after completion
  steps: ThinkingStep[];
  state: 'pending' | 'running' | 'done';
  collapsed: boolean;
}

/** Deep search step with icon metadata. */
export interface DeepSearchStep {
  content: string;   // HTML content
  icon?: string;     // Material Icon name
}

/** A single message in the chat window. */
export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  /** Index of this user message (0-based, only for role=user). */
  userMessageIndex?: number;
  thinkingSteps?: ThinkingStep[];
  thinkingCollapsed?: boolean;
  deepSearchSteps?: DeepSearchStep[];
  deepSearchCollapsed?: boolean;
  suggestiveActions?: SuggestiveAction[];
  chatId?: string | number | null;
  messageId?: string | null;
  conversationTitle?: string | null;
  timestamp?: Date;
  isStreaming?: boolean;
  isEditing?: boolean;
  editText?: string;
  citations?: Citation[];
  /** Optional Chart.js spec rendered below the message body. */
  chart?: ChartSpec;
}

/** Conversation session from /conversations endpoint. */
export interface Conversation {
  Id: number;
  UserId: string;
  Title: string;
  /** Original LangGraph chat_session_id — used to restore thread for edit/regenerate. */
  ChatSessionId?: string | null;
  ConversationType: string;
  CreatedAt: string;
  ModifiedAt: string;
}

/** Stored message from /conversations/{user_id}/{chat_id}/messages. */
export interface StoredMessage {
  Id: number;
  ConversationSessionId: number;
  MessageId: string;
  UserId: string;
  UserPrompt: string;
  SourcePrompt: string;
  AiContentFreeForm: string;
  SummarizedContent: string;
  ChartSpec?: string | ChartSpec | null;
  CreatedAt: string;
}

/** Request body for POST /chat. */
export interface ChatRequest {
  input_type: 'ask';
  user_input: string;
  is_free_form: boolean;
  user_id: string;
  chat_id?: string | null;
  chat_session_id?: string | null;
  function: string[];
  sub_function: string[];
  source_url: string[];
  start_date: string;
  end_date: string;
  preferred_language?: string;
  content_type?: 'qa_pair' | 'document';
  /** User rank — mandatory. Drives backend personalisation and RBAC. */
  rank_code: number;
  rank_name: string;
  /** User GUI / Employee ID — mandatory. Drives Expense / Scorecard RLS. */
  gui: string;
  /** User country (full name) — mandatory. Drives location-aware personalisation. */
  location: string;
  /** User service line — mandatory. Drives service-line-aware personalisation. */
  service_line: string;
  /** Optional soft hint for the supervisor (UI agent-tab selection). null = auto. */
  preferred_agent?: string | null;
}

/** Request body for POST /chat/edit. */
export interface EditRequest {
  user_id: string;
  chat_session_id: string;
  message_index: number;
  new_input: string;
  is_free_form: boolean;
  function: string[];
  sub_function: string[];
  source_url: string[];
  start_date: string;
  end_date: string;
  content_type?: 'qa_pair' | 'document';
  /** User rank — mandatory. */
  rank_code: number;
  rank_name: string;
  /** User GUI / Employee ID — mandatory. */
  gui: string;
  /** User country (full name) — mandatory. */
  location: string;
  /** User service line — mandatory. */
  service_line: string;
  /** Optional soft hint for the supervisor (UI agent-tab selection). null = auto. */
  preferred_agent?: string | null;
}

/** Request body for POST /chat/regenerate. */
export interface RegenerateRequest {
  user_id: string;
  chat_id: string;
  chat_session_id: string;
}

/** Request body for POST /chat/cancel. */
export interface CancelRequest {
  user_id: string;
  chat_session_id: string;
}

/** Request body for PATCH rename. */
export interface RenameRequest {
  title: string;
}

/** Request body for POST /feedback. */
export interface FeedbackRequest {
  user_id: string;
  message_id: string;
  rating: number;
  comments?: string;
  created_by?: string;
  modified_by?: string;
}
