// Made by `npm run types` from the backend. Do not edit.

/** What this Podium allows. Hosted leaves out what is only safe on your own computer. */
export interface Abilities {
  connections: boolean
  mcp_programs: boolean
  modules: boolean
}

export interface Answer {
  message_id: string
  index: number
  decision: "allow" | "chat" | "always" | "deny"
}

/** A value that only the person knows. */
export interface BlankOut {
  name: string
  field: "args" | "env" | "headers" | "url" | "cwd"
  key: string | null
  placeholder: string
}

/** Only the fields that are sent are changed. */
export interface ChatChanges {
  title?: string | null
  project_id?: string | null
  pinned?: boolean | null
  archived?: boolean | null
  temporary?: boolean | null
  leaf_id?: string | null
  settings?: Record<string, unknown> | null
}

export interface ChatIds {
  ids: string[]
}

export interface ChatOut {
  id: string
  title: string | null
  project_id: string | null
  settings: Record<string, unknown>
  leaf_id: string | null
  temporary: boolean
  pinned_at: string | null
  archived_at: string | null
  created_at: string
  updated_at: string
}

export interface ChatPage {
  pinned: ChatOut[]
  chats: ChatOut[]
  more: boolean
}

export interface ChatWithMessages {
  chat: ChatOut
  messages: MessageOut[]
  run_id: string | null
}

/** Only the fields that are sent are changed. A new address needs the key again. */
export interface ConnectionChanges {
  name?: string | null
  protocol?: "openai-chat" | "openai-responses" | "anthropic" | "gemini" | "ollama" | null
  base_url?: string | null
  key?: string | null
  key_env?: string | null
  headers?: Record<string, string> | null
  options?: Record<string, unknown> | null
  enabled?: boolean | null
  position?: number | null
  save_anyway?: boolean
}

export interface ConnectionOut {
  id: string
  name: string
  preset: string
  protocol: "openai-chat" | "openai-responses" | "anthropic" | "gemini" | "ollama"
  base_url: string
  local: boolean
  has_key: boolean
  key_hint: string
  key_env?: string | null
  header_names: string[]
  options: Record<string, unknown>
  models: ModelInfo[]
  models_at?: string | null
  enabled: boolean
  last_error?: Refusal | null
}

export interface Copy {
  message_id: string
}

/** Something that can be used at once: a key in the environment, or a runtime that answers. */
export interface Detected {
  preset: string
  name: string
  base_url: string
  key_env: string | null
  models: number | null
}

/** Nothing follows. A stream that stops without it was cut off: connect again. */
export interface EndFrame {
  type: "end"
}

export interface EngineOut {
  id: string
  name: string
  description: string
  needs: "key" | "address" | "nothing"
  ready: boolean
  key_url: string | null
}

export interface ErrorOut {
  kind: string
  message: string
  detail: string
  retry_after: number | null
  [other: string]: unknown
}

export interface ExportKey {
  key: string
}

/** Only the fields that are sent are changed. */
export interface FileChanges {
  name?: string | null
  project_id?: string | null
}

export interface FileFound {
  id: string
  name: string
  mime: string
  kind: "image" | "pdf" | "audio" | "text" | "other"
  size: number
  status: "processing" | "ready" | "error"
  error: string | null
  page_count: number | null
  tokens: number | null
  chat_id: string | null
  project_id: string | null
  created_at: string
  place: string | null
}

export interface FileOut {
  id: string
  name: string
  mime: string
  kind: "image" | "pdf" | "audio" | "text" | "other"
  size: number
  status: "processing" | "ready" | "error"
  error: string | null
  page_count: number | null
  tokens: number | null
  chat_id: string | null
  project_id: string | null
  created_at: string
}

export interface FilePage {
  files: FileFound[]
  more: boolean
}

export interface FilePart {
  type: "file"
  file_id: string
  name: string
  mime: string
  kind: string
  size: number
}

export interface FileText {
  text: string
  pages: string[] | null
}

export interface FileUse {
  chat_id: string
}

export interface Found {
  chats: ChatOut[]
  messages: MessageFound[]
}

/** A server in the text, with everything that has to be sent to add it. Nothing is saved yet. */
export interface FoundServer {
  name: string
  command: string | null
  args: string[]
  cwd: string | null
  env: Record<string, string>
  url: string | null
  headers: Record<string, string>
  missing: BlankOut[]
  warning: string | null
}

/** The JSON after `data: ` in each event. */
export type FrameOut = SnapshotFrame | PartFrame | TextFrame | MessageFrame | TitleFrame | EndFrame

export interface Health {
  version: string
  proof: string
}

export interface ImportOut {
  id: string
  source: "chatgpt" | "claude" | "podium"
  file_name: string
  state: "working" | "done" | "failed"
  chats: number
  messages: number
  files: number
  memories: number
  skipped: number
  unreadable: number
  projects: number
  prompts: number
  skills: number
  error: string | null
  instructions: string | null
  offers: Offer[]
  created_at: string
}

export interface Imported {
  skills: SkillOut[]
  notes: string[]
}

export interface Link {
  url: string
  title: string
}

export interface LogOut {
  lines: string[]
}

/** Only the fields that are sent are changed. */
export interface ManyChanges {
  ids: string[]
  project_id?: string | null
  archived?: boolean | null
}

export interface MeOut {
  user_id: string
  guest: boolean
  settings: UserSettings
  files_key: string
  abilities: Abilities
}

/** Only the fields that are sent are changed. */
export interface MemoryChanges {
  content?: string | null
  category?: "fact" | "preference" | "context" | null
  waiting?: false | null
}

export interface MemoryOut {
  id: string
  category: "fact" | "preference" | "context"
  content: string
  waiting: boolean
  origin: string
  chat_id: string | null
  edited: boolean
  created_at: string
  updated_at: string
}

export interface MessageFound {
  chat_id: string
  title: string | null
  message_id: string
  snippet: string
  archived: boolean
  updated_at: string
}

/** A message that is finished, complete. */
export interface MessageFrame {
  type: "message"
  message: MessageOut
}

export interface MessageOut {
  id: string
  parent_id: string | null
  role: "user" | "assistant"
  status: "running" | "complete" | "stopped" | "error" | "interrupted"
  parts: (TextPart | ReasoningPart | ToolPart | FilePart | QuotePart | SkillPart | SearchPart | SourcesPart | NoticePart)[]
  model: ModelUsed | null
  usage: UsageOut | null
  error: ErrorOut | null
  created_at: string
  finished_at: string | null
}

/** What is known about a model. None means nobody said, so nothing is ruled out. */
export interface ModelInfo {
  id: string
  name: string
  kind: "chat" | "embedding" | "image" | "transcription" | "other"
  context?: number | null
  max_output?: number | null
  images?: boolean | null
  pdfs?: boolean | null
  tools?: boolean | null
  reasoning?: Reasoning | null
  web_search: boolean
  transcribes?: boolean | null
  price?: Price | null
  released?: string | null
  ends?: string | null
  loaded?: boolean | null
  size?: number | null
  note: string
}

export interface ModelRef {
  connection_id: string
  model_id: string
}

export interface ModelToLoad {
  model_id: string
}

/** One model, over all the days that were asked for. */
export interface ModelTotals {
  connection_id: string
  connection: string
  model_id: string
  model: string
  replies: number
  input: number
  output: number
  cached: number
  cost: number
  unpriced: number
}

/** Kept with the reply, so it stays labelled after the connection is gone. */
export interface ModelUsed {
  connection_id: string | null
  connection: string
  id: string
  name: string
  effort: string | null
}

/** What a chat starts with. Ignored when the chat exists. */
export interface NewChat {
  project_id?: string | null
  temporary?: boolean
}

/** A preset with a key is enough. "custom" needs an address. */
export interface NewConnection {
  preset?: string
  name?: string | null
  protocol?: "openai-chat" | "openai-responses" | "anthropic" | "gemini" | "ollama" | null
  base_url?: string | null
  key?: string | null
  key_env?: string | null
  headers?: Record<string, string>
  options?: Record<string, unknown>
  save_anyway?: boolean
}

export interface NewMemory {
  content: string
  category?: "fact" | "preference" | "context"
}

export interface NewMessage {
  id: string
  parts: (TextPart | FilePart | QuotePart | SkillPart)[]
}

export interface NewProject {
  name: string
  instructions?: string
  settings?: Record<string, unknown>
}

export interface NewPrompt {
  name: string
  content: string
}

export interface NewReply {
  id: string
  model: ModelRef
  effort?: string | null
}

/** A send, an edit, another try, or one question to several models.
 * 
 * The browser makes the ids. It can show everything before the server answers, and sending the
 * same request twice does no harm. */
export interface NewRun {
  chat_id: string
  chat?: NewChat
  parent_id?: string | null
  message?: NewMessage | null
  replies: NewReply[]
  options?: RunOptions
  time_zone?: string
}

/** A command or an address. */
export interface NewServer {
  name: string
  command?: string | null
  args?: string[]
  cwd?: string | null
  env?: Record<string, unknown>
  url?: string | null
  headers?: Record<string, unknown>
  confirmed?: boolean
}

export interface NewSkill {
  name: string
  description: string
  body: string
  files?: Record<string, string>
}

export interface NewToken {
  id: string
  name: string
  hint: string
  created_at: string
  last_used_at: string | null
  token: string
}

/** Something Podium itself has to say about the reply. */
export interface NoticePart {
  type: "notice"
  kind: string
  text: string
}

/** Something in the file that would change what models are told. It is the person who applies it. */
export interface Offer {
  kind: "settings" | "project" | "skill"
  id: string | null
  name: string
  change: Record<string, unknown>
}

export interface OtherApp {
  id: string
  name: string
  ways: Way[]
}

export interface OwnModule {
  name: string
  version: string
}

export interface OwnModules {
  folder: string
  modules: OwnModule[]
}

/** A new part, or a new version of one. */
export interface PartFrame {
  type: "part"
  id: string
  index: number
  part: TextPart | ReasoningPart | ToolPart | FilePart | QuotePart | SkillPart | SearchPart | SourcesPart | NoticePart
}

export interface PastedText {
  text: string
}

/** A provider or runtime Podium knows, so that only the key is left to enter. */
export interface PresetOut {
  id: string
  name: string
  protocol: "openai-chat" | "openai-responses" | "anthropic" | "gemini" | "ollama"
  base_url: string
  address_example: string
  local: boolean
  key: "needed" | "optional"
  key_url: string
  key_prefixes: string[]
  key_env: string[]
}

/** Dollars per million tokens. */
export interface Price {
  input: number
  output: number
  cached?: number | null
  cache_write?: number | null
}

/** What an app on this computer starts instead of calling the address. It needs no token. */
export interface Program {
  command: string
  args: string[]
  env: Record<string, string>
}

/** Only the fields that are sent are changed. */
export interface ProjectChanges {
  name?: string | null
  instructions?: string | null
  pinned?: boolean | null
  settings?: Record<string, unknown> | null
}

export interface ProjectOut {
  id: string
  name: string
  instructions: string
  settings: Record<string, unknown>
  pinned_at: string | null
  chats: number
  files: number
  created_at: string
  updated_at: string
}

/** Only the fields that are sent are changed. */
export interface PromptChanges {
  name?: string | null
  content?: string | null
}

export interface PromptOut {
  id: string
  name: string
  content: string
  created_at: string
  updated_at: string
}

/** A passage the person selected and replies to. */
export interface QuotePart {
  type: "quote"
  text: string
  message_id: string | null
}

/** How a model's thinking can be set. No efforts means: on or off is all there is. */
export interface Reasoning {
  efforts: string[]
  default?: string | null
  can_turn_off: boolean
}

export interface ReasoningPart {
  type: "reasoning"
  text: string
  ms: number | null
  step: number
}

export interface Refusal {
  kind: string
  message: string
  detail: string
}

/** How the composer was set. Kept with the chat, so it opens the same way again. */
export interface RunOptions {
  web?: boolean
  memory?: boolean
  off?: string[]
  params?: Record<string, number | string | boolean>
  context_limit?: number | null
}

export interface RunOut {
  id: string
  chat_id: string
  waiting: boolean
}

/** A web search the provider ran by itself. */
export interface SearchPart {
  type: "search"
  id: string
  query: string
  status: "running" | "done"
  step: number
}

export interface SecretIn {
  value: string
}

export interface SecretOut {
  name: string
  hint: string
  from: "saved" | "environment"
}

/** Only the fields that are sent are changed. A command that changed has to be confirmed again.
 * 
 * `confirmed` is the `to_confirm` of the server the person was looking at when they agreed to the command,
 * with the changes sent here. If it changed since then in another window, nothing is saved. */
export interface ServerChanges {
  name?: string | null
  enabled?: boolean | null
  command?: string | null
  args?: string[] | null
  cwd?: string | null
  env?: Record<string, unknown> | null
  url?: string | null
  headers?: Record<string, unknown> | null
  rules?: Record<string, "ask" | "allow" | "off"> | null
  confirmed?: string | null
}

/** What a server offered last time stands in while it is not ready. */
export interface ServerOut {
  id: string
  name: string
  title: string | null
  command: string | null
  args: string[]
  cwd: string | null
  env_names: string[]
  to_confirm: string
  url: string | null
  header_names: string[]
  enabled: boolean
  state: "off" | "starting" | "ready" | "needs_ok" | "sign_in" | "failed"
  message: string | null
  tools: ServerTool[]
  protocol: string | null
  version: string | null
  signed_in: boolean
}

export interface ServerTool {
  name: string
  title: string
  description: string
  rule: "ask" | "allow" | "off"
  changed: boolean
  read_only: boolean
}

export interface Session {
  token: string
  ends: number | null
}

/** What other apps can use. */
export interface Share {
  on: boolean
  tools: string[] | null
}

export interface SharedTool {
  name: string
  title: string
  about: string
  enabled: boolean
}

export interface Sharing {
  enabled: boolean
  tools: SharedTool[]
  address: string
  program: Program | null
  placeholder: string
  apps: OtherApp[]
}

/** Only the fields that are sent are changed. */
export interface SharingChanges {
  enabled?: boolean | null
  tools?: string[] | null
}

export interface SignIn {
  code?: string | null
  password?: string | null
}

export interface SignInAnswer {
  address: string
}

export interface SignInPage {
  url: string
}

/** Empty, unless the service has to know Podium first. Then this is what it gave the person. */
export interface SignInStart {
  client_id?: string | null
  client_secret?: string | null
}

/** Only the fields that are sent are changed. */
export interface SkillChanges {
  name?: string | null
  description?: string | null
  body?: string | null
  files?: Record<string, string> | null
  enabled?: boolean | null
}

export interface SkillOut {
  id: string
  name: string
  description: string
  enabled: boolean
  created_at: string
  updated_at: string
}

/** A skill the person picked with /name. Its instructions go along with the message. */
export interface SkillPart {
  type: "skill"
  name: string
}

/** Always the first frame: the chat and its running messages as they are now. */
export interface SnapshotFrame {
  type: "snapshot"
  run_id: string
  chat_id: string
  title: string | null
  messages: MessageOut[]
}

/** Pages the provider's own search used. */
export interface SourcesPart {
  type: "sources"
  items: Link[]
}

/** Text to add at the end of a text or reasoning part. */
export interface TextFrame {
  type: "text"
  id: string
  index: number
  text: string
}

export interface TextPart {
  type: "text"
  text: string
  step: number
}

export interface TitleFrame {
  type: "title"
  chat_id: string
  title: string
}

export interface TokenIn {
  name: string
}

export interface TokenOut {
  id: string
  name: string
  hint: string
  created_at: string
  last_used_at: string | null
}

export interface ToolOut {
  name: string
  title: string
  description: string
  rule: "allow" | "ask" | "off"
  usual: "allow" | "ask"
  missing: string | null
}

/** `output` is exactly what the model read. `data` is for the interface only. */
export interface ToolPart {
  type: "tool"
  id: string
  name: string
  title: string
  server: ToolSource | null
  input: Record<string, unknown>
  status: "pending" | "approval" | "running" | "done" | "error" | "denied" | "stopped"
  can_allow_always: boolean
  why: string
  progress: string | null
  output: string | null
  data: Record<string, unknown> | null
  files: FilePart[]
  sources: Link[]
  ms: number | null
  step: number
}

export interface ToolSource {
  id: string
  name: string
}

export interface UsageOut {
  input: number
  output: number
  cached: number
  reasoning: number
  context: number
  cost: number | null
  ttft_ms: number | null
  ms: number | null
  tps: number | null
}

/** Every default is what a new person gets. */
export interface UserSettings {
  about: string
  instructions: string
  default_model: ModelRef | null
  helper_model: ModelRef | null
  embedding_model: ModelRef | null
  image_model: ModelRef | null
  transcription_model: ModelRef | null
  name_chats: "model" | "first_words"
  memory: boolean
  memory_from_chats: boolean
  past_chats: boolean
  search_engine: string
  tool_rules: Record<string, "allow" | "ask" | "off">
  share: Share
  ui: Record<string, unknown>
}

/** One way to connect an app: what to do, and the text to do it with. */
export interface Way {
  kind: "program" | "address"
  how: string
  text: string
  format: "shell" | "json"
}

export interface Welcome {
  mode: "local" | "hosted"
  version: string
  takes_password: boolean
  clerk_key: string
  takes_guests: boolean
}

export interface WholeSkill {
  id: string
  name: string
  description: string
  enabled: boolean
  created_at: string
  updated_at: string
  body: string
  files: Record<string, string>
}

export interface WordsOut {
  text: string
}

export interface Routes {
  /** What the sign-in page needs to know. Open to everyone. */
  "GET /welcome": { args: object; answer: Welcome }
  "POST /session": { args: { body: SignIn }; answer: Session }
  "POST /guest/session": { args: object; answer: Session }
  /** Everything the interface needs before it can show anything. */
  "GET /me": { args: object; answer: MeOut }
  "GET /health": { args: { nonce?: string }; answer: Health }
  /** Only the fields that are sent are changed. In `ui`, too, where null removes a key. */
  "PATCH /settings": { args: { body: Partial<UserSettings> }; answer: UserSettings }
  "GET /presets": { args: object; answer: PresetOut[] }
  "GET /connections": { args: object; answer: ConnectionOut[] }
  /** Asks the provider for its models first. When that fails, nothing is saved and the answer says why. */
  "POST /connections": { args: { body: NewConnection }; answer: ConnectionOut }
  /** What this computer has to offer and is not connected yet. Empty when hosted. */
  "GET /connections/detect": { args: object; answer: Detected[] }
  "PATCH /connections/{connection_id}": { args: { connection_id: string; body: ConnectionChanges }; answer: ConnectionOut }
  "DELETE /connections/{connection_id}": { args: { connection_id: string }; answer: void }
  /** Ask for the model list again. A failure is stored as last_error and keeps the old list. */
  "POST /connections/{connection_id}/refresh": { args: { connection_id: string }; answer: ConnectionOut }
  /** Get a local model into memory before the first message. Does nothing for other providers. */
  "POST /connections/{connection_id}/load": { args: { connection_id: string; body: ModelToLoad }; answer: void }
  "GET /runs": { args: object; answer: RunOut[] }
  /** Closing the connection does not stop the replies. Only /stop does. */
  "POST /runs": { args: { body: NewRun }; answer: FrameOut }
  /** Everything so far, then what follows. 404 when the run is over: the chat has the result. */
  "GET /runs/{run_id}/events": { args: { run_id: string }; answer: FrameOut }
  "POST /runs/{run_id}/stop": { args: { run_id: string }; answer: void }
  /** Allow or decline a tool call that waits for the person. */
  "POST /runs/{run_id}/answer": { args: { run_id: string; body: Answer }; answer: void }
  /** Newest first. `before` is the updated_at of the last chat already shown. */
  "GET /chats": { args: { project_id?: string | null; archived?: boolean; before?: string | null; limit?: number }; answer: ChatPage }
  /** Also those in projects and in the archive, and temporary ones. */
  "DELETE /chats": { args: object; answer: void }
  "GET /chats/{chat_id}": { args: { chat_id: string }; answer: ChatWithMessages }
  "PATCH /chats/{chat_id}": { args: { chat_id: string; body: ChatChanges }; answer: ChatOut }
  /** The same change for many chats: into a project, out of it, into the archive or back. */
  "POST /chats/change": { args: { body: ManyChanges }; answer: void }
  /** One or many. Ids that are not there are ignored, so a repeated request is fine. */
  "POST /chats/delete": { args: { body: ChatIds }; answer: void }
  /** A new chat with everything up to one message. */
  "POST /chats/{chat_id}/copy": { args: { chat_id: string; body: Copy }; answer: ChatOut }
  "GET /search": { args: { q: string }; answer: Found }
  /** Those of a project, else the library. Newest first. */
  "GET /files": { args: { project_id?: string | null }; answer: FileOut[] }
  /** A form with `file`, and `chat_id` or `project_id` unless it goes into the library. A chat that does not
   * exist yet is made. A file that takes long to read comes back as "processing". */
  "POST /files": { args: { body: FormData }; answer: FileOut }
  /** Those of all chats, of all projects and of the library with this text in their names, newest first. */
  "GET /files/all": { args: { text?: string; in_chats?: boolean; limit?: number }; answer: FilePage }
  "GET /files/{file_id}": { args: { file_id: string }; answer: FileOut }
  "PATCH /files/{file_id}": { args: { file_id: string; body: FileChanges }; answer: FileOut }
  /** With `unsent`, only a file that was added to a message which never went out: no message of its chat has it. */
  "DELETE /files/{file_id}": { args: { file_id: string; unsent?: boolean }; answer: void }
  /** The file as a message in this chat can have it: itself when the chat can reach it, else a copy. */
  "POST /files/{file_id}/use": { args: { file_id: string; body: FileUse }; answer: FileOut }
  /** What Podium read in the file. */
  "GET /files/{file_id}/text": { args: { file_id: string }; answer: FileText }
  /** The file itself, for pictures and downloads. Their addresses cannot carry a header, so `key` is the
   * files_key of GET /me. */
  "GET /files/{file_id}/content": { args: { file_id: string; key?: string }; answer: void }
  /** The body is the recording itself, in a format that the chosen model can read. */
  "POST /dictation": { args: { body: Blob }; answer: WordsOut }
  /** Pinned ones first, then the ones used last. */
  "GET /projects": { args: object; answer: ProjectOut[] }
  "POST /projects": { args: { body: NewProject }; answer: ProjectOut }
  "PATCH /projects/{project_id}": { args: { project_id: string; body: ProjectChanges }; answer: ProjectOut }
  /** Its chats stay and leave the project. Its files are deleted. */
  "DELETE /projects/{project_id}": { args: { project_id: string }; answer: void }
  "GET /prompts": { args: object; answer: PromptOut[] }
  "POST /prompts": { args: { body: NewPrompt }; answer: PromptOut }
  "PATCH /prompts/{prompt_id}": { args: { prompt_id: string; body: PromptChanges }; answer: PromptOut }
  "DELETE /prompts/{prompt_id}": { args: { prompt_id: string }; answer: void }
  "GET /skills": { args: object; answer: SkillOut[] }
  "POST /skills": { args: { body: NewSkill }; answer: WholeSkill }
  "GET /skills/{skill_id}": { args: { skill_id: string }; answer: WholeSkill }
  "PATCH /skills/{skill_id}": { args: { skill_id: string; body: SkillChanges }; answer: WholeSkill }
  "DELETE /skills/{skill_id}": { args: { skill_id: string }; answer: void }
  /** Takes a SKILL.md, or a .zip or .skill archive with one or several skills. Same names are replaced. */
  "POST /skills/import": { args: { body: FormData }; answer: Imported }
  /** Newest first. `q` keeps those that contain every typed word. */
  "GET /memories": { args: { q?: string }; answer: MemoryOut[] }
  "POST /memories": { args: { body: NewMemory }; answer: MemoryOut }
  "DELETE /memories": { args: object; answer: void }
  "PATCH /memories/{memory_id}": { args: { memory_id: string; body: MemoryChanges }; answer: MemoryOut }
  "DELETE /memories/{memory_id}": { args: { memory_id: string }; answer: void }
  "GET /tools": { args: object; answer: ToolOut[] }
  "GET /search-engines": { args: object; answer: EngineOut[] }
  /** The keys this person can use, with those from the environment. */
  "GET /secrets": { args: object; answer: SecretOut[] }
  "PUT /secrets/{name}": { args: { name: string; body: SecretIn }; answer: SecretOut }
  "DELETE /secrets/{name}": { args: { name: string }; answer: void }
  "GET /mcp/share": { args: object; answer: Sharing }
  "PATCH /mcp/share": { args: { body: SharingChanges }; answer: Sharing }
  "GET /tokens": { args: object; answer: TokenOut[] }
  "POST /tokens": { args: { body: TokenIn }; answer: NewToken }
  "DELETE /tokens/{token_id}": { args: { token_id: string }; answer: void }
  "GET /mcp/servers": { args: object; answer: ServerOut[] }
  /** Does not wait for the server. Without `confirmed` a program is saved, but not started. */
  "POST /mcp/servers": { args: { body: NewServer }; answer: ServerOut }
  /** Finds the servers in whatever a README shows. Nothing is saved, started or opened. */
  "POST /mcp/servers/read": { args: { body: PastedText }; answer: FoundServer[] }
  "PATCH /mcp/servers/{server_id}": { args: { server_id: string; body: ServerChanges }; answer: ServerOut }
  "DELETE /mcp/servers/{server_id}": { args: { server_id: string }; answer: void }
  "POST /mcp/servers/{server_id}/restart": { args: { server_id: string }; answer: ServerOut }
  "GET /mcp/servers/{server_id}/log": { args: { server_id: string }; answer: LogOut }
  /** The service sends the browser back to /sign-in/finish of the interface this request came from. */
  "POST /mcp/servers/{server_id}/sign-in": { args: { server_id: string; body: SignInStart }; answer: SignInPage }
  "POST /mcp/sign-in/finish": { args: { body: SignInAnswer }; answer: ServerOut }
  "POST /mcp/servers/{server_id}/sign-out": { args: { server_id: string }; answer: ServerOut }
  /** Newest first. */
  "GET /imports": { args: object; answer: ImportOut[] }
  /** A form with `file`: the export of ChatGPT, Claude or Podium. It is read in the background. */
  "POST /imports": { args: { body: FormData }; answer: ImportOut }
  "GET /imports/{import_id}": { args: { import_id: string }; answer: ImportOut }
  /** Also deletes the chats that came with it. */
  "DELETE /imports/{import_id}": { args: { import_id: string }; answer: void }
  /** For the address of one download, which is a plain link and cannot carry a header. It opens everything a person
   * has, so it is another one than the files_key of GET /me, and only lasts until the download has begun. */
  "POST /export/key": { args: object; answer: ExportKey }
  /** The branch being shown, as a file. `thinking` is about the Markdown. The JSON always has all of it, so that
   * an import gives the same chat again. */
  "GET /chats/{chat_id}/export": { args: { chat_id: string; format?: "markdown" | "json"; thinking?: boolean; key?: string }; answer: void }
  /** All of a person's data as a zip: chats as JSON and as Markdown, files, projects, prompts, skills, memories
   * and settings. Never keys, tokens or sign-ins. */
  "GET /export": { args: { key?: string }; answer: void }
  /** By model, from this day on. Also what deleted and temporary chats used. */
  "GET /usage": { args: { since?: string | null }; answer: ModelTotals[] }
  "GET /modules": { args: object; answer: OwnModules }
  /** The file. A browser loads scripts without a header, so `key` is the files_key of GET /me. */
  "GET /modules/{name}.js": { args: { name: string; key?: string }; answer: void }
}
