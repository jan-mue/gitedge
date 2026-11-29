import type { Message } from "@ag-ui/client"
import { zodResolver } from "@hookform/resolvers/zod"
import { code } from "@streamdown/code"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowUp, Check, ChevronDown, CircleCheck, Copy, Loader2, Square, SquareTerminal, Terminal } from "lucide-react"
import { type ReactNode, useEffect, useMemo, useState } from "react"
import { useForm } from "react-hook-form"
import { Streamdown } from "streamdown"
import "streamdown/styles.css"
import { z } from "zod"
import {
  agentsCancelRunMutation,
  agentsMessagesOptions,
  agentsMessagesQueryKey,
  agentsRunsOptions,
  agentsRunsQueryKey,
  agentsSessionsQueryKey,
  agentsSubmitMutation,
} from "@/client/@tanstack/react-query.gen"
import {
  Bubble,
  BubbleContent,
  Button,
  ChatItem,
  Message as ChatMessage,
  ChatScroller,
  CommandOutput,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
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
import type { RunPublic, SessionPublic } from "./api"
import { type CommandLog, type ReasoningTiming, useAgentRun } from "./use-agent-run"

type ToolCall = { id: string; function: { name: string; arguments: string } }

const promptSchema = z.object({ prompt: z.string().trim().min(1).max(100000) })
const isRestrictedZenModel = (model: string) =>
  model.startsWith("opencode-zen:") && (model.endsWith("-free") || model === "opencode-zen:big-pickle")

const titleCase = (value: string) =>
  value.replace(/[-_:]/g, " ").replace(/\b\w/g, (character) => character.toUpperCase())

const modelProvider = (model: string) => (model.includes(":") ? model.slice(0, model.indexOf(":")) : "Other")
const modelName = (model: string) => (model.includes(":") ? model.slice(model.indexOf(":") + 1) : model)
const modelLabel = (model: string) => titleCase(modelName(model))

const groupModels = (models: string[]) => {
  const groups = new Map<string, string[]>()
  for (const model of models) {
    const provider = modelProvider(model)
    groups.set(provider, [...(groups.get(provider) ?? []), model])
  }
  return [...groups.entries()]
}

const formatDuration = (seconds: number) =>
  seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`

const CONTEXT_WINDOW = 320_000
const formatTokens = (tokens: number) => (tokens >= 1000 ? `${(tokens / 1000).toFixed(1)}k` : `${tokens}`)
const estimateTokens = (messages: Message[]) => {
  let characters = 0
  for (const message of messages) {
    characters += messageText(message).length
    if ("toolCalls" in message)
      for (const call of message.toolCalls ?? [])
        characters += call.function.name.length + call.function.arguments.length
  }
  return Math.round(characters / 4) + 12_000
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

const ModelSelector = ({
  model,
  models,
  onModelChange,
}: {
  model: string
  models: string[]
  onModelChange: (value: string) => void
}) => (
  <DropdownMenu>
    <DropdownMenuTrigger asChild>
      <InputGroupButton size="sm" variant="ghost" aria-label="Model">
        {model ? modelLabel(model) : "Select model"}
        <ChevronDown className="size-3 text-muted-foreground" />
      </InputGroupButton>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end" appearance="filter">
      {models.length ? (
        <DropdownMenuRadioGroup value={model} onValueChange={onModelChange}>
          {groupModels(models).map(([provider, values]) => (
            <DropdownMenuGroup key={provider}>
              <DropdownMenuLabel>{titleCase(provider)}</DropdownMenuLabel>
              {values.map((value) => (
                <DropdownMenuRadioItem key={value} value={value}>
                  {modelLabel(value)}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuGroup>
          ))}
        </DropdownMenuRadioGroup>
      ) : (
        <DropdownMenuItem disabled>No models available</DropdownMenuItem>
      )}
    </DropdownMenuContent>
  </DropdownMenu>
)

export const AgentComposer = ({
  model,
  models = [],
  onModelChange,
  onSend,
  pending,
  onStop,
  placeholder = "Describe a task…",
  header,
  tokens,
}: {
  model: string
  models?: string[]
  onModelChange: (value: string) => void
  onSend: (prompt: string) => Promise<unknown>
  pending: boolean
  onStop?: () => void
  placeholder?: string
  header?: ReactNode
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
      {header}
      <InputGroup appearance={header ? "chatAttached" : "chat"}>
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
          <ModelSelector model={model} models={models} onModelChange={onModelChange} />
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
      {isRestrictedZenModel(model) && (
        <p className="mt-2 text-xs text-muted-foreground">
          Free Zen models are restricted to the OpenCode client. They cannot be used from GitEdge.
        </p>
      )}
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

const SetupHeader = () => (
  <div className="space-y-2 pb-2 text-center">
    <div className="mx-auto flex size-16 items-center justify-center rounded-2xl border border-primary/30 bg-primary/15">
      <SquareTerminal className="size-8 text-primary" />
    </div>
    <h2 className="font-semibold text-foreground">Environment setup</h2>
    <p className="mx-auto max-w-lg text-sm text-muted-foreground">
      The agent gets your repositories ready for cloud chats, asking you to review changes and provide details along the
      way.
    </p>
  </div>
)

const MessageList = ({
  messages,
  loading,
  busy,
  logs,
  reasoningTimes,
}: {
  messages: Message[]
  loading: boolean
  busy: boolean
  logs: CommandLog[]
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
        <ChatItem key={message.id} messageId={message.id} scrollAnchor={message.role === "user"}>
          <MessageView
            message={message}
            streaming={busy && index === visible.length - 1}
            toolResults={toolResults}
            logs={logById}
            reasoningTimes={reasoningTimes}
          />
        </ChatItem>
      ))}
    </>
  )
}

const RunStatus = ({ active, busy }: { active?: RunPublic; busy: boolean }) => {
  const [now, setNow] = useState(() => Date.now())
  const running = !!active || busy
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [running])
  if (!running) return null
  if (active?.status === "pending")
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin text-primary" />
        Preparing cloud workspace…
      </p>
    )
  const seconds = active
    ? Math.max(
        0,
        Math.round(
          ((active.finished_at ? Date.parse(active.finished_at) : now) - Date.parse(active.created_at)) / 1000,
        ),
      )
    : 0
  return (
    <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin text-primary" />
      Working for {formatDuration(seconds)}
    </p>
  )
}

const RunFailures = ({ turns }: { turns?: RunPublic[] }) => (
  <>
    {turns
      ?.filter((turn) => turn.status === "failed" || turn.status === "cancelled")
      .map((turn) => (
        <p key={turn.id} className="text-sm text-muted-foreground">
          {turn.status === "cancelled" ? "Run stopped" : `Run failed: ${turn.error ?? "Unknown error"}`}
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
  session,
  model,
  models,
  onModelChange,
}: {
  session: SessionPublic
  model: string
  models: string[]
  onModelChange: (value: string) => void
}) => {
  const query = useQueryClient()
  const history = useQuery({
    ...agentsMessagesOptions({ path: { session_id: session.id } }),
    staleTime: Infinity,
  })
  const turns = useQuery({
    ...agentsRunsOptions({ path: { session_id: session.id } }),
    refetchInterval: 5000,
  })
  const lastFinished = turns.data
    ?.filter((turn) => turn.status !== "pending" && turn.status !== "running")
    .slice(-1)[0]?.id
  useEffect(() => {
    if (lastFinished)
      query.invalidateQueries({ queryKey: agentsMessagesQueryKey({ path: { session_id: session.id } }) })
  }, [lastFinished, query, session.id])
  const active = turns.data?.find((turn) => turn.status === "pending" || turn.status === "running")
  const historyMessages = (history.data ?? []) as unknown as Message[]
  const live = useAgentRun(session.id, active, historyMessages, !history.isPending && !history.isFetching)
  const submitRun = useMutation({ ...agentsSubmitMutation() })
  const submit = async (prompt: string) => {
    await submitRun.mutateAsync({
      path: { session_id: session.id },
      body: { request_id: crypto.randomUUID(), prompt, model },
    })
    await query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { session_id: session.id } }) })
    await query.invalidateQueries({ queryKey: agentsSessionsQueryKey() })
  }
  const cancel = useMutation({
    ...agentsCancelRunMutation(),
    onSuccess: () => query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { session_id: session.id } }) }),
  })
  const messages = live.messages.length > 0 ? live.messages : historyMessages
  const tokens = useMemo(() => estimateTokens(messages), [messages])
  const error =
    (history.error ? extractErrorMessage(history.error) : "") ||
    (turns.error ? extractErrorMessage(turns.error) : "") ||
    live.error ||
    (cancel.error ? extractErrorMessage(cancel.error) : "")
  return (
    <>
      <ChatScroller>
        {session.kind === "setup" && <SetupHeader />}
        <MessageList
          messages={messages}
          loading={history.isPending}
          busy={live.busy}
          logs={live.logs}
          reasoningTimes={live.reasoningTimes}
        />
        <RunStatus active={active} busy={live.busy} />
        <RunFailures turns={turns.data} />
        <ConversationError message={error} active={!!active} onReconnect={live.reconnect} />
      </ChatScroller>
      <div className="mx-auto w-full max-w-3xl px-4 pb-6 pt-2">
        <AgentComposer
          model={model}
          models={models}
          onModelChange={onModelChange}
          onSend={submit}
          pending={!!active || live.busy}
          onStop={() => active && cancel.mutate({ path: { run_id: active.id } })}
          placeholder="Work with the agent"
          tokens={tokens}
        />
      </div>
    </>
  )
}
