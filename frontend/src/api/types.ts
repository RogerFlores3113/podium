// The shapes of the API under the names the interface uses.
import type { MessageOut, NewMessage } from './schema'

export type {
  ChatOut as Chat,
  ConnectionOut as Connection,
  Detected,
  ErrorOut as Failure,
  FilePart,
  Link,
  MemoryOut as Memory,
  MeOut as Me,
  MessageOut as Message,
  ModelInfo,
  ModelRef,
  ModelUsed,
  NewReply,
  NewRun,
  NoticePart,
  OwnModule,
  PresetOut as Preset,
  ProjectOut as Project,
  PromptOut as Prompt,
  QuotePart,
  ReasoningPart,
  RunOptions,
  SearchPart,
  SkillOut as Skill,
  SkillPart,
  SourcesPart,
  TextPart,
  ToolPart,
  UsageOut as Usage,
  UserSettings,
  Welcome,
} from './schema'

/** A piece of a message. */
export type Part = MessageOut['parts'][number]
/** A piece of a message a person wrote. */
export type UserPart = NewMessage['parts'][number]
export type Decision = 'allow' | 'chat' | 'always' | 'deny'
