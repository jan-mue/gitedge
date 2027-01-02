import type { Message } from "@ag-ui/client"
import { zodResolver } from "@hookform/resolvers/zod"
import { code } from "@streamdown/code"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowUp, Check, ChevronDown, CircleCheck, Copy, Loader2, Search, Square, Terminal } from "lucide-react"
import { memo, useEffect, useMemo, useRef, useState } from "react"
import { useForm } from "react-hook-form"
import { Streamdown } from "streamdown"
import "streamdown/styles.css"
import { z } from "zod"
import {
  agentsCancelRunMutation,
  agentsConversationsQueryKey,
  agentsMessagesOptions,
  agentsMessagesQueryKey,
  agentsRunsOptions,
  agentsRunsQueryKey,
  agentsSubmitMutation,
} from "@/client/@tanstack/react-query.gen"
import {
  BranchPicker,
  BranchPickerContent,
  BranchPickerTrigger,
  Bubble,
  BubbleContent,
  Button,
  ChatItem,
  Message as ChatMessage,
  ChatScroller,
  CommandOutput,
  Input,
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupTextarea,
  MessageContent,
  MessageFooter,
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/design-system"
import { focusListOption } from "@/lib/list-navigation"
import { cn } from "@/lib/utils"
import { extractErrorMessage } from "@/utils"
import type { ReasoningEffort, RunPublic } from "./api"
import { type CommandLog, type ReasoningTiming, useAgentRun } from "./use-agent-run"

type ToolCall = { id: string; function: { name: string; arguments: string } }

const promptSchema = z.object({ prompt: z.string().trim().min(1).max(100000) })
const STREAMDOWN_PLUGINS = { code }

const titleCase = (value: string) =>
  value.replace(/[-_:]/g, " ").replace(/\b\w/g, (character) => character.toUpperCase())
const modelName = (model: string) => (model.includes(":") ? model.slice(model.indexOf(":") + 1) : model)
const modelLabel = (model: string) => titleCase(modelName(model))

const MODEL_PROVIDER_ORDER = ["opencode-go", "opencode-zen", "ollama"]
const MODEL_PROVIDER_LABELS: Record<string, string> = {
  "opencode-go": "OpenCode Go",
  "opencode-zen": "OpenCode Zen",
  ollama: "Ollama",
}
const modelProviderId = (model: string) => (model.includes(":") ? model.slice(0, model.indexOf(":")) : "other")
const modelProviderLabel = (provider: string) => MODEL_PROVIDER_LABELS[provider] ?? titleCase(provider)
const groupModels = (models: string[], query: string) => {
  const groups = new Map<string, string[]>()
  for (const value of models) {
    const provider = modelProviderId(value)
    const label = modelProviderLabel(provider)
    if (query && !modelLabel(value).toLowerCase().includes(query) && !label.toLowerCase().includes(query)) continue
    groups.set(provider, [...(groups.get(provider) ?? []), value])
  }
  return [...groups.entries()]
    .sort(([left], [right]) => {
      const leftIndex = MODEL_PROVIDER_ORDER.indexOf(left)
      const rightIndex = MODEL_PROVIDER_ORDER.indexOf(right)
      return (
        (leftIndex === -1 ? MODEL_PROVIDER_ORDER.length : leftIndex) -
          (rightIndex === -1 ? MODEL_PROVIDER_ORDER.length : rightIndex) || left.localeCompare(right)
      )
    })
    .map(([provider, items]) => ({ provider, label: modelProviderLabel(provider), models: items }))
}

const formatDuration = (seconds: number) =>
  seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`

const CONTEXT_WINDOW = 32_000
const formatTokens = (tokens: number) => (tokens >= 1000 ? `${(tokens / 1000).toFixed(1)}k` : `${tokens}`)
const estimateTokens = (messages: Message[]) => {
  let characters = 0
  for (const message of messages) characters += messageText(message).length
  return Math.round(characters / 4)
}

const ContextUsage = ({ tokens }: { tokens: number }) => {
  const percent = Math.min(100, Math.round((tokens / CONTEXT_WINDOW) * 100))
  const radius = 6
  const circumference = 2 * Math.PI * radius
  return (
    <span
      title={`Estimated context: ${tokens.toLocaleString()} of ${CONTEXT_WINDOW.toLocaleString()} tokens used`}
      className={cn(
        "flex items-center gap-1.5 px-2 py-1 text-xs tabular-nums",
        percent >= 80 ? "text-warning" : "text-muted-foreground",
      )}
    >
      <svg width="16" height="16" viewBox="0 0 16 16" className="-rotate-90" aria-hidden>
        <circle cx="8" cy="8" r={radius} fill="none" stroke="currentColor" strokeOpacity={0.2} strokeWidth="2" />
        <circle
          cx="8"
          cy="8"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - percent / 100)}
          strokeLinecap="round"
        />
      </svg>
      {formatTokens(tokens)} ({percent}%)
    </span>
  )
}

const REASONING_EFFORTS: { value: ReasoningEffort; label: string }[] = [
  { value: "none", label: "None" },
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High" },
]

const reasoningLabel = (value: ReasoningEffort) =>
  REASONING_EFFORTS.find((effort) => effort.value === value)?.label ?? titleCase(value)

const ModelSettingsSelector = ({
  model,
  models,
  reasoningEffort,
  onModelChange,
  onReasoningEffortChange,
}: {
  model: string
  models: string[]
  reasoningEffort: ReasoningEffort
  onModelChange: (value: string) => void
  onReasoningEffortChange: (value: ReasoningEffort) => void
}) => {
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState("")
  const input = useRef<HTMLInputElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const changeOpen = (next: boolean) => {
    setOpen(next)
    if (next) setSearch("")
  }
  const query = search.trim().toLowerCase()
  const groups = useMemo(() => groupModels(models, query), [models, query])

  return (
    <BranchPicker open={open} onOpenChange={changeOpen}>
      <BranchPickerTrigger asChild>
        <InputGroupButton size="sm" variant="ghost" aria-label="Model and reasoning">
          <span className="text-foreground">{model ? modelLabel(model) : "Select model"}</span>
          <span className="text-muted-foreground">{reasoningLabel(reasoningEffort)}</span>
          <ChevronDown className="size-3 text-muted-foreground" />
        </InputGroupButton>
      </BranchPickerTrigger>
      <BranchPickerContent
        aria-label="Model and reasoning"
        align="end"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          input.current?.focus()
          requestAnimationFrame(() => {
            list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" })
          })
        }}
      >
        {models.length > 0 && (
          <div className="border-b border-border p-2">
            <div className="relative">
              <Input
                ref={input}
                type="text"
                aria-label="Search models"
                placeholder="Search models..."
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                onKeyDown={(event) => focusListOption(event, list.current, true)}
                appearance="branchSearch"
              />
              <Search
                aria-hidden="true"
                className="pointer-events-none absolute top-1/2 right-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
              />
            </div>
          </div>
        )}
        <div
          ref={list}
          role="listbox"
          aria-label="Models"
          className="max-h-72 overflow-y-auto py-1"
          onKeyDown={(event) => focusListOption(event, list.current)}
        >
          {groups.map((group) => (
            <fieldset key={group.provider} className="m-0 min-w-0 border-0 p-0">
              <legend className="w-full px-3 pb-1 pt-2 text-xs font-medium text-muted-foreground">{group.label}</legend>
              {group.models.map((value) => (
                <Button
                  key={value}
                  type="button"
                  role="option"
                  aria-label={modelLabel(value)}
                  aria-selected={model === value}
                  variant="branchItem"
                  size="branchItem"
                  onClick={() => {
                    onModelChange(value)
                    changeOpen(false)
                  }}
                >
                  {model === value ? (
                    <Check aria-hidden="true" className="size-3.5 shrink-0 text-primary" />
                  ) : (
                    <span aria-hidden="true" className="w-3.5 shrink-0" />
                  )}
                  <span className="truncate">{modelLabel(value)}</span>
                </Button>
              ))}
            </fieldset>
          ))}
        </div>
        {!models.length && (
          <p role="status" className="px-3 py-4 text-center text-sm text-muted-foreground">
            No models available
          </p>
        )}
        {models.length > 0 && !groups.length && (
          <p role="status" className="px-3 py-4 text-center text-sm text-muted-foreground">
            No models found
          </p>
        )}
        <div className="border-t border-border py-1" role="radiogroup" aria-label="Reasoning">
          <p className="px-3 pb-1 pt-2 text-xs font-medium text-muted-foreground">Reasoning</p>
          {REASONING_EFFORTS.map((effort) => (
            <Button
              key={effort.value}
              type="button"
              role="radio"
              aria-checked={reasoningEffort === effort.value}
              variant="branchItem"
              size="branchItem"
              onClick={() => onReasoningEffortChange(effort.value)}
            >
              {reasoningEffort === effort.value ? (
                <Check aria-hidden="true" className="size-3.5 shrink-0 text-primary" />
              ) : (
                <span aria-hidden="true" className="w-3.5 shrink-0" />
              )}
              <span className="truncate">{effort.label}</span>
            </Button>
          ))}
        </div>
      </BranchPickerContent>
    </BranchPicker>
  )
}

export const AgentComposer = ({
  model,
  models = [],
  reasoningEffort,
  onModelChange,
  onReasoningEffortChange,
  onSend,
  pending,
  onStop,
  placeholder = "Describe a task…",
  tokens,
}: {
  model: string
  models?: string[]
  reasoningEffort: ReasoningEffort
  onModelChange: (value: string) => void
  onReasoningEffortChange: (value: ReasoningEffort) => void
  onSend: (prompt: string) => Promise<boolean>
  pending: boolean
  onStop?: () => void
  placeholder?: string
  tokens?: number
}) => {
  const form = useForm<{ prompt: string }>({ resolver: zodResolver(promptSchema), defaultValues: { prompt: "" } })
  const [sending, setSending] = useState(false)
  const [error, setError] = useState("")
  const send = async (values: { prompt: string }) => {
    if (!model || sending || pending) return
    setSending(true)
    setError("")
    try {
      if (await onSend(values.prompt)) form.reset()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to send message")
    } finally {
      setSending(false)
    }
  }
  return (
    <form className="relative" onSubmit={form.handleSubmit(send)}>
      <InputGroup appearance="chat">
        <label htmlFor="agent-message" className="sr-only">
          Message agent
        </label>
        <InputGroupTextarea
          id="agent-message"
          {...form.register("prompt")}
          rows={2}
          placeholder={placeholder}
          disabled={pending || sending}
          appearance="chat"
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault()
              form.handleSubmit(send)()
            }
          }}
        />
        <InputGroupAddon align="block-end" appearance="chatFooter">
          {tokens !== undefined && <ContextUsage tokens={tokens} />}
          <ModelSettingsSelector
            model={model}
            models={models}
            reasoningEffort={reasoningEffort}
            onModelChange={onModelChange}
            onReasoningEffortChange={onReasoningEffortChange}
          />
          {pending && onStop ? (
            <InputGroupButton
              type="button"
              size="icon-sm"
              variant="default"
              aria-label="Stop agent"
              appearance="chatSend"
              onClick={onStop}
            >
              <Square className="size-3 fill-current" />
            </InputGroupButton>
          ) : (
            <InputGroupButton
              type="submit"
              size="icon-sm"
              variant="default"
              aria-label="Send message"
              appearance="chatSend"
              disabled={!form.watch("prompt").trim() || pending || sending || !model}
            >
              <ArrowUp className="size-4" />
            </InputGroupButton>
          )}
        </InputGroupAddon>
      </InputGroup>
      {(error || form.formState.errors.prompt) && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {error || form.formState.errors.prompt?.message}
        </p>
      )}
    </form>
  )
}

const messageText = (message: Message) => {
  const content = "content" in message ? message.content : undefined
  if (typeof content === "string") return content
  if (!Array.isArray(content)) return ""
  return content.map((part) => ("text" in part ? part.text : "")).join("\n")
}

const ReasoningLine = ({ text, streaming, timing }: { text: string; streaming: boolean; timing?: ReasoningTiming }) => {
  const [open, setOpen] = useState<boolean>()
  const [, tick] = useState(0)
  useEffect(() => {
    if (!streaming || !timing || timing.end) return
    const timer = setInterval(() => tick((value) => value + 1), 1000)
    return () => clearInterval(timer)
  }, [streaming, timing])
  const expanded = open ?? streaming
  const seconds = timing ? Math.max(0, Math.round(((timing.end ?? Date.now()) - timing.start) / 1000)) : undefined
  const title = streaming
    ? seconds === undefined
      ? "Thinking"
      : `Thinking for ${formatDuration(seconds)}`
    : seconds === undefined
      ? "Thought"
      : `Thought for ${formatDuration(seconds)}`
  const line = (
    <TraceLine status={streaming ? "running" : undefined}>
      <TraceIcon>
        {streaming ? <Loader2 className="size-4 animate-spin text-primary" /> : <CircleCheck className="size-4" />}
      </TraceIcon>
      <TraceTitle>{title}</TraceTitle>
    </TraceLine>
  )
  if (!text) return line
  return (
    <Trace>
      <TraceCollapsible open={expanded} onOpenChange={setOpen}>
        <TraceCollapsibleTrigger>{line}</TraceCollapsibleTrigger>
        <TraceCollapsibleContent>{text}</TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  )
}

const UserMessage = ({ text }: { text: string }) => {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    await navigator.clipboard?.writeText(text)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }
  return (
    <ChatMessage align="end" role="article" aria-label="user message">
      <MessageContent>
        <Bubble>
          <BubbleContent>{text}</BubbleContent>
        </Bubble>
        <MessageFooter>
          <Button variant="ghost" size="icon-xs" onClick={copy} aria-label="Copy message" title="Copy">
            {copied ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
          </Button>
        </MessageFooter>
      </MessageContent>
    </ChatMessage>
  )
}

const toolCommand = (call: ToolCall) => {
  try {
    const parsed = JSON.parse(call.function.arguments) as Record<string, unknown>
    const command = parsed.command ?? parsed.cmd ?? parsed.script
    if (typeof command === "string") return command
  } catch {
    // Arguments stream in; fall back to the tool name until they parse.
  }
  return call.function.name
}

const logText = (log?: CommandLog) =>
  log
    ? Object.values(log.lines)
        .sort((left, right) => left.sequence - right.sequence)
        .map((line) => line.chunk)
        .join("")
    : ""

const ToolRun = ({ call, result, log }: { call: ToolCall; result?: Message; log?: CommandLog }) => {
  const [open, setOpen] = useState(false)
  const command = toolCommand(call)
  const failed = result ? "error" in result && !!result.error : false
  const output = [logText(log), result ? messageText(result) : ""].filter(Boolean).join("\n")
  const running = !result
  const line = (
    <TraceLine status={running ? "running" : failed ? "error" : undefined}>
      <TraceIcon>
        {running ? <Loader2 className="size-4 animate-spin text-primary" /> : <Terminal className="size-4" />}
      </TraceIcon>
      <TraceTitle>{running ? `Running ${command}` : failed ? `Failed to run ${command}` : `Ran ${command}`}</TraceTitle>
    </TraceLine>
  )
  if (!output) return <Trace>{line}</Trace>
  return (
    <Trace>
      <TraceCollapsible open={open} onOpenChange={setOpen}>
        <TraceCollapsibleTrigger>{line}</TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          <CommandOutput output={output} status={failed ? "error" : "success"} />
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  )
}

const ToolResult = ({ text }: { text: string }) => {
  const [open, setOpen] = useState(false)
  return (
    <Trace>
      <TraceCollapsible open={open} onOpenChange={setOpen}>
        <TraceCollapsibleTrigger>
          <TraceLine>
            <TraceIcon>
              <Terminal className="size-4" />
            </TraceIcon>
            <TraceTitle>Tool result</TraceTitle>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          <CommandOutput output={text} status="success" />
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  )
}

const MessageView = ({
  message,
  streaming,
  toolResults,
  logs,
  reasoningTimes,
}: {
  message: Message
  streaming: boolean
  toolResults: Map<string, Message>
  logs: Map<string, CommandLog>
  reasoningTimes: Record<string, ReasoningTiming>
}) => {
  const text = messageText(message)
  if (message.role === "reasoning")
    return (
      <ChatMessage align="start">
        <MessageContent>
          <ReasoningLine text={text} streaming={streaming} timing={reasoningTimes[message.id]} />
        </MessageContent>
      </ChatMessage>
    )
  if (message.role === "tool")
    return (
      <ChatMessage align="start">
        <MessageContent>
          <ToolResult text={text} />
        </MessageContent>
      </ChatMessage>
    )
  if (message.role === "user") return <UserMessage text={text} />
  const toolCalls = "toolCalls" in message ? message.toolCalls : undefined
  return (
    <ChatMessage align="start">
      <MessageContent>
        {toolCalls?.map((call) => (
          <ToolRun key={call.id} call={call as ToolCall} result={toolResults.get(call.id)} log={logs.get(call.id)} />
        ))}
        {text && (
          <Streamdown
            className="break-words text-sm leading-relaxed"
            isAnimating={streaming}
            animated
            caret={streaming ? "block" : undefined}
            plugins={STREAMDOWN_PLUGINS}
          >
            {text}
          </Streamdown>
        )}
      </MessageContent>
    </ChatMessage>
  )
}

const MessageList = ({
  messages,
  logs,
  loading,
  streaming,
  reasoningTimes,
}: {
  messages: Message[]
  logs: CommandLog[]
  loading: boolean
  streaming: boolean
  reasoningTimes: Record<string, ReasoningTiming>
}) => {
  const toolResults = useMemo(() => {
    const results = new Map<string, Message>()
    for (const message of messages)
      if (message.role === "tool" && "toolCallId" in message) results.set(message.toolCallId, message)
    return results
  }, [messages])
  const toolCallIds = useMemo(() => {
    const ids = new Set<string>()
    for (const message of messages)
      if (message.role === "assistant" && "toolCalls" in message)
        for (const call of message.toolCalls ?? []) ids.add(call.id)
    return ids
  }, [messages])
  const logById = useMemo(() => new Map(logs.map((log) => [log.commandId, log])), [logs])
  const visible = messages.filter(
    (message) => !(message.role === "tool" && "toolCallId" in message && toolCallIds.has(message.toolCallId)),
  )
  return (
    <>
      {loading && <p className="text-sm text-muted-foreground">Loading conversation…</p>}
      {visible.map((message, index) => (
        <ChatItem key={message.id} messageId={message.id}>
          <MessageView
            message={message}
            streaming={streaming && index === visible.length - 1}
            toolResults={toolResults}
            logs={logById}
            reasoningTimes={reasoningTimes}
          />
        </ChatItem>
      ))}
    </>
  )
}

const RunStatus = ({ active, processing, started }: { active?: RunPublic; processing: boolean; started: boolean }) => {
  if (!active || started) return null
  return (
    <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin text-primary" />
      {processing ? "Processing input…" : "Queueing run…"}
    </p>
  )
}

const RunFailures = ({ runs }: { runs?: RunPublic[] }) => (
  <>
    {runs
      ?.filter((run) => run.status === "failed" || run.status === "cancelled")
      .map((run) => (
        <p key={run.id} className="text-sm text-muted-foreground">
          {run.status === "cancelled" ? "Run stopped" : `Run failed: ${run.error ?? "Unknown error"}`}
        </p>
      ))}
  </>
)

const ConversationError = ({
  message,
  active,
  onReconnect,
}: {
  message: string
  active: boolean
  onReconnect: () => void
}) => {
  if (!message) return null
  return (
    <div role="alert" className="space-y-2 text-sm text-destructive">
      <p>{message}</p>
      {active && (
        <Button variant="outline" onClick={onReconnect}>
          Reconnect
        </Button>
      )}
    </div>
  )
}

export const AgentConversation = memo(function AgentConversation({
  conversationId,
  model,
  models,
  reasoningEffort,
  onModelChange,
  onReasoningEffortChange,
}: {
  conversationId: string
  model: string
  models: string[]
  reasoningEffort: ReasoningEffort
  onModelChange: (value: string) => void
  onReasoningEffortChange: (value: ReasoningEffort) => void
}) {
  const query = useQueryClient()
  const history = useQuery({
    ...agentsMessagesOptions({ path: { conversation_id: conversationId } }),
    staleTime: Infinity,
  })
  const runs = useQuery(agentsRunsOptions({ path: { conversation_id: conversationId } }))
  const lastFinished = runs.data?.filter((run) => run.status !== "pending" && run.status !== "running").slice(-1)[0]?.id
  useEffect(() => {
    if (lastFinished)
      query.invalidateQueries({ queryKey: agentsMessagesQueryKey({ path: { conversation_id: conversationId } }) })
  }, [lastFinished, query, conversationId])
  const active = runs.data?.find((run) => run.status === "pending" || run.status === "running")
  const historyMessages = (history.data ?? []) as unknown as Message[]
  const live = useAgentRun(conversationId, active, historyMessages, !history.isPending)
  const submitRun = useMutation({ ...agentsSubmitMutation() })
  const submit = async (prompt: string) => {
    try {
      await submitRun.mutateAsync({
        path: { conversation_id: conversationId },
        body: { request_id: crypto.randomUUID(), prompt, model, reasoning_effort: reasoningEffort },
      })
    } finally {
      await query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { conversation_id: conversationId } }) })
      await query.invalidateQueries({ queryKey: agentsConversationsQueryKey() })
    }
    return true
  }
  const cancel = useMutation({
    ...agentsCancelRunMutation(),
    onSuccess: () => {
      query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { conversation_id: conversationId } }) })
      query.invalidateQueries({ queryKey: agentsConversationsQueryKey() })
    },
  })
  const messages = live.messages.length >= historyMessages.length ? live.messages : historyMessages
  const tokens = useMemo(() => estimateTokens(messages), [messages])
  const error =
    (history.error ? extractErrorMessage(history.error) : "") ||
    (runs.error ? extractErrorMessage(runs.error) : "") ||
    live.error ||
    (cancel.error ? extractErrorMessage(cancel.error) : "")
  return (
    <>
      <ChatScroller>
        <MessageList
          messages={messages}
          logs={live.logs}
          loading={history.isPending}
          streaming={live.streaming}
          reasoningTimes={live.reasoningTimes}
        />
        <RunStatus active={active} processing={live.processing} started={live.started} />
        <RunFailures runs={runs.data} />
        <ConversationError message={error} active={!!active} onReconnect={live.reconnect} />
      </ChatScroller>
      <div className="mx-auto w-full max-w-3xl px-4 pb-6 pt-2">
        <AgentComposer
          model={model}
          models={models}
          reasoningEffort={reasoningEffort}
          onModelChange={onModelChange}
          onReasoningEffortChange={onReasoningEffortChange}
          onSend={submit}
          pending={!!active || live.busy}
          onStop={() => active && cancel.mutate({ path: { run_id: active.id } })}
          placeholder="Ask the agent"
          tokens={tokens}
        />
      </div>
    </>
  )
})
