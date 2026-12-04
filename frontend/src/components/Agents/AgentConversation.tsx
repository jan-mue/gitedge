import type { Message } from "@ag-ui/client"
import { zodResolver } from "@hookform/resolvers/zod"
import { code } from "@streamdown/code"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowUp, Check, ChevronDown, CircleCheck, Copy, Loader2, Square } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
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
  Bubble,
  BubbleContent,
  Button,
  ChatItem,
  Message as ChatMessage,
  ChatScroller,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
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
import { cn } from "@/lib/utils"
import { extractErrorMessage } from "@/utils"
import type { ConversationPublic, ReasoningEffort, RunPublic } from "./api"
import { type ReasoningTiming, useAgentRun } from "./use-agent-run"

const promptSchema = z.object({ prompt: z.string().trim().min(1).max(100000) })

const titleCase = (value: string) =>
  value.replace(/[-_:]/g, " ").replace(/\b\w/g, (character) => character.toUpperCase())
const modelName = (model: string) => (model.includes(":") ? model.slice(model.indexOf(":") + 1) : model)
const modelLabel = (model: string) => titleCase(modelName(model))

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
}) => (
  <DropdownMenu>
    <DropdownMenuTrigger asChild>
      <InputGroupButton size="sm" variant="ghost" aria-label="Model and reasoning">
        <span className="text-foreground">{model ? modelLabel(model) : "Select model"}</span>
        <span className="text-muted-foreground">{reasoningLabel(reasoningEffort)}</span>
        <ChevronDown className="size-3 text-muted-foreground" />
      </InputGroupButton>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end" appearance="filter">
      <DropdownMenuLabel>
        <span className="text-xs font-normal text-muted-foreground">Model</span>
      </DropdownMenuLabel>
      {models.length ? (
        models.map((value) => (
          <DropdownMenuItem
            key={value}
            role="menuitemradio"
            aria-checked={model === value}
            onSelect={() => onModelChange(value)}
          >
            <span className="flex-1">{modelLabel(value)}</span>
            {model === value && <Check className="size-4 text-foreground" />}
          </DropdownMenuItem>
        ))
      ) : (
        <DropdownMenuItem disabled>No models available</DropdownMenuItem>
      )}
      <DropdownMenuSeparator />
      <DropdownMenuLabel>
        <span className="text-xs font-normal text-muted-foreground">Reasoning</span>
      </DropdownMenuLabel>
      {REASONING_EFFORTS.map((effort) => (
        <DropdownMenuItem
          key={effort.value}
          role="menuitemradio"
          aria-checked={reasoningEffort === effort.value}
          onSelect={() => onReasoningEffortChange(effort.value)}
        >
          <span className="flex-1">{effort.label}</span>
          {reasoningEffort === effort.value && <Check className="size-4 text-foreground" />}
        </DropdownMenuItem>
      ))}
    </DropdownMenuContent>
  </DropdownMenu>
)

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

const MessageView = ({
  message,
  streaming,
  reasoningTimes,
}: {
  message: Message
  streaming: boolean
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
  if (message.role === "user") return <UserMessage text={text} />
  if (message.role !== "assistant") return null
  return (
    <ChatMessage align="start">
      <MessageContent>
        {text && (
          <Streamdown
            className="break-words text-sm leading-relaxed"
            isAnimating={streaming}
            animated={streaming}
            caret={streaming ? "block" : undefined}
            plugins={{ code }}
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
  loading,
  busy,
  reasoningTimes,
}: {
  messages: Message[]
  loading: boolean
  busy: boolean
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
        if (message.role === "reasoning" && index < lastUserIndex) return null
        return (
          <ChatItem key={message.id} messageId={message.id} scrollAnchor={message.role === "user"}>
            <MessageView
              message={message}
              streaming={busy && index === messages.length - 1}
              reasoningTimes={reasoningTimes}
            />
          </ChatItem>
        )
      })}
    </>
  )
}

const RunStatus = ({ active, started }: { active?: RunPublic; started: boolean }) => {
  if (!active || started) return null
  return (
    <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin text-primary" />
      Queueing run…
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

export const AgentConversation = ({
  conversation,
  model,
  models,
  reasoningEffort,
  onModelChange,
  onReasoningEffortChange,
}: {
  conversation: ConversationPublic
  model: string
  models: string[]
  reasoningEffort: ReasoningEffort
  onModelChange: (value: string) => void
  onReasoningEffortChange: (value: ReasoningEffort) => void
}) => {
  const query = useQueryClient()
  const history = useQuery({
    ...agentsMessagesOptions({ path: { conversation_id: conversation.id } }),
    staleTime: Infinity,
  })
  const runs = useQuery(agentsRunsOptions({ path: { conversation_id: conversation.id } }))
  const lastFinished = runs.data?.filter((run) => run.status !== "pending" && run.status !== "running").slice(-1)[0]?.id
  useEffect(() => {
    if (lastFinished)
      query.invalidateQueries({ queryKey: agentsMessagesQueryKey({ path: { conversation_id: conversation.id } }) })
  }, [lastFinished, query, conversation.id])
  const active = runs.data?.find((run) => run.status === "pending" || run.status === "running")
  const historyMessages = (history.data ?? []) as unknown as Message[]
  const live = useAgentRun(conversation.id, active, historyMessages, !history.isPending && !history.isFetching)
  const submitRun = useMutation({ ...agentsSubmitMutation() })
  const submit = async (prompt: string) => {
    try {
      await submitRun.mutateAsync({
        path: { conversation_id: conversation.id },
        body: { request_id: crypto.randomUUID(), prompt, model, reasoning_effort: reasoningEffort },
      })
    } finally {
      await query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { conversation_id: conversation.id } }) })
      await query.invalidateQueries({ queryKey: agentsConversationsQueryKey() })
    }
  }
  const cancel = useMutation({
    ...agentsCancelRunMutation(),
    onSuccess: () => {
      query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { conversation_id: conversation.id } }) })
      query.invalidateQueries({ queryKey: agentsConversationsQueryKey() })
    },
  })
  const messages = active && live.messages.length > 0 ? live.messages : historyMessages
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
          loading={history.isPending}
          busy={live.busy}
          reasoningTimes={live.reasoningTimes}
        />
        <RunStatus active={active} started={live.started} />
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
}
