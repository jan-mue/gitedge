import type { Message } from "@ag-ui/client"
import { zodResolver } from "@hookform/resolvers/zod"
import { code } from "@streamdown/code"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowUp, Check, ChevronDown, CircleCheck, Copy, Loader2, Search, Square } from "lucide-react"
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
import { logAgentEvent, messageStats } from "./logging"
import { type ReasoningTiming, useAgentRun } from "./use-agent-run"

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
  onSend: (prompt: string) => Promise<unknown>
  pending: boolean
  onStop?: () => void
  placeholder?: string
  tokens?: number
}) => {
  const form = useForm<{ prompt: string }>({ resolver: zodResolver(promptSchema), defaultValues: { prompt: "" } })
  const [sending, setSending] = useState(false)
  const [error, setError] = useState("")
  const send = async (values: { prompt: string }) => {
    setSending(true)
    setError("")
    try {
      await onSend(values.prompt)
      form.reset()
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
    <ChatMessage align="end">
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

const MessageView = memo(function MessageView({
  role,
  text,
  streaming,
  timing,
}: {
  role: Message["role"]
  text: string
  streaming: boolean
  timing?: ReasoningTiming
}) {
  if (role === "reasoning") {
    if (!text && !streaming) return null
    return (
      <ChatMessage align="start">
        <MessageContent>
          <ReasoningLine text={text} streaming={streaming} timing={timing} />
        </MessageContent>
      </ChatMessage>
    )
  }
  if (role === "user") return <UserMessage text={text} />
  if (role !== "assistant") return null
  return (
    <ChatMessage align="start">
      <MessageContent>
        {text && (
          <Streamdown
            className="break-words text-sm leading-relaxed"
            isAnimating={streaming}
            animated
            caret="block"
            plugins={STREAMDOWN_PLUGINS}
          >
            {text}
          </Streamdown>
        )}
      </MessageContent>
    </ChatMessage>
  )
})

const MessageList = ({
  messages,
  loading,
  streaming,
  reasoningTimes,
}: {
  messages: Message[]
  loading: boolean
  streaming: boolean
  reasoningTimes: Record<string, ReasoningTiming>
}) => {
  let lastUserIndex = -1
  messages.forEach((message, index) => {
    if (message.role === "user") lastUserIndex = index
  })
  return (
    <>
      {loading && <p className="text-sm text-muted-foreground">Loading conversation…</p>}
      {messages.map((message, index) => {
        const text = messageText(message)
        if (message.role === "reasoning" && index < lastUserIndex) return null
        return (
          <ChatItem
            key={message.id}
            messageId={message.id}
            scrollAnchor={message.role === "user" && index < lastUserIndex}
          >
            <MessageView
              role={message.role}
              text={text}
              streaming={streaming && index === messages.length - 1}
              timing={reasoningTimes[message.id]}
            />
          </ChatItem>
        )
      })}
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
  const live = useAgentRun(conversationId, active, historyMessages, !history.isPending && !history.isFetching)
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
  }
  const cancel = useMutation({
    ...agentsCancelRunMutation(),
    onSuccess: () => {
      query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { conversation_id: conversationId } }) })
      query.invalidateQueries({ queryKey: agentsConversationsQueryKey() })
    },
  })
  const messageSource = live.messages.length >= historyMessages.length ? "live" : "history"
  const messages = messageSource === "live" ? live.messages : historyMessages
  const latestMessageState = useRef({
    conversationId,
    messageSource,
    active,
    history,
    liveMessages: live.messages,
    historyMessages,
    messages,
  })
  latestMessageState.current = {
    conversationId,
    messageSource,
    active,
    history,
    liveMessages: live.messages,
    historyMessages,
    messages,
  }
  const messageLogSignature = [
    conversationId,
    messageSource,
    active?.id ?? "",
    active?.status ?? "",
    history.isPending,
    history.isFetching,
    history.dataUpdatedAt,
    live.messages.length,
    historyMessages.length,
    messageStats(messages).duplicate_message_count,
  ].join("|")
  useEffect(() => {
    const state = latestMessageState.current
    logAgentEvent("agent conversation messages resolved", {
      conversation_id: state.conversationId,
      message_source: state.messageSource,
      message_signature: messageLogSignature,
      active_run_id: state.active?.id,
      active_run_status: state.active?.status,
      history_pending: state.history.isPending,
      history_fetching: state.history.isFetching,
      history_data_updated_at: state.history.dataUpdatedAt,
      history_message_count: state.historyMessages.length,
      live_message_count: state.liveMessages.length,
      ...messageStats(state.messages),
    })
  }, [messageLogSignature])
  const lastUserMessageId = messages.filter((message) => message.role === "user").slice(-1)[0]?.id
  const tokens = useMemo(() => estimateTokens(messages), [messages])
  const error =
    (history.error ? extractErrorMessage(history.error) : "") ||
    (runs.error ? extractErrorMessage(runs.error) : "") ||
    live.error ||
    (cancel.error ? extractErrorMessage(cancel.error) : "")
  return (
    <>
      <ChatScroller scrollOn={lastUserMessageId}>
        <MessageList
          messages={messages}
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
