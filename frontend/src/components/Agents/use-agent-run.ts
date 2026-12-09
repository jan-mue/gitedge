import { HttpAgent, type Message } from "@ag-ui/client"
import { EventType } from "@ag-ui/core"
import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useRef, useState } from "react"
import {
  agentsConversationsQueryKey,
  agentsEnvironmentsQueryKey,
  agentsMessagesQueryKey,
  agentsRunsQueryKey,
  notificationsListNotificationsQueryKey,
} from "@/client/@tanstack/react-query.gen"
import { agentHeaders, agentsBase, type RunPublic } from "./api"
import { durableAgentStream } from "./durable-stream"

export type CommandLog = {
  commandId: string
  lines: Record<string, { stream: string; chunk: string; sequence: number }>
}

export type ReasoningTiming = { start: number; end?: number }

const messageHasText = (message: Message) => {
  const content = "content" in message ? message.content : undefined
  if (typeof content === "string") return content.length > 0
  return Array.isArray(content) && content.some((part) => "text" in part && part.text.length > 0)
}

const isModelOutput = (message: Message) =>
  message.role === "reasoning" || (message.role === "assistant" && messageHasText(message))

export const useAgentRun = (conversationId: string, run: RunPublic | undefined, history: Message[], ready: boolean) => {
  const query = useQueryClient()
  const initial = useRef(history)
  initial.current = history
  const [messages, setMessages] = useState<Message[]>([])
  const [logs, setLogs] = useState<Record<string, CommandLog>>({})
  const [reasoningTimes, setReasoningTimes] = useState<Record<string, ReasoningTiming>>({})
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [processing, setProcessing] = useState(false)
  const [started, setStarted] = useState(false)
  const [streaming, setStreaming] = useState(false)
  const [retry, setRetry] = useState(0)
  const runId = run?.id
  const prompt = run?.prompt
  // biome-ignore lint/correctness/useExhaustiveDependencies(retry): explicitly restart the same subscription on reconnect
  useEffect(() => {
    if (!runId || !ready) return
    let mounted = true
    let stopped = false
    const initialMessageCount = initial.current.length + 1
    setBusy(true)
    setProcessing(false)
    setStarted(false)
    setStreaming(false)
    setError("")
    setLogs({})
    const timings: Record<string, ReasoningTiming> = {}
    const publishTimings = () =>
      setReasoningTimes(Object.fromEntries(Object.entries(timings).map(([id, timing]) => [id, { ...timing }])))
    const client = new HttpAgent({
      url: `${agentsBase}/runs/${runId}/events`,
      threadId: conversationId,
      initialMessages: [...initial.current, { id: `user-${runId}`, role: "user", content: prompt ?? "" }],
      fetch: (url, request) => durableAgentStream(url, agentHeaders(), request.signal),
    })
    setMessages([...client.messages])
    client
      .runAgent(
        { runId },
        {
          onEvent: ({ event }) => {
            if (!mounted) return
            if (event.type === EventType.RUN_STARTED) {
              setProcessing(true)
              return
            }
            if (
              event.type === EventType.REASONING_MESSAGE_START ||
              event.type === EventType.TEXT_MESSAGE_START ||
              event.type === EventType.TOOL_CALL_START
            ) {
              setStreaming(true)
            }
            if (
              event.type === EventType.REASONING_MESSAGE_END ||
              event.type === EventType.TEXT_MESSAGE_END ||
              event.type === EventType.TOOL_CALL_END
            ) {
              setStreaming(false)
            }
            if (event.type !== EventType.REASONING_MESSAGE_START && event.type !== EventType.REASONING_MESSAGE_END)
              return
            const messageId = "messageId" in event && typeof event.messageId === "string" ? event.messageId : undefined
            if (!messageId) return
            const timestamp = "timestamp" in event && typeof event.timestamp === "number" ? event.timestamp : Date.now()
            if (event.type === EventType.REASONING_MESSAGE_START) {
              timings[messageId] = { start: timestamp }
            } else {
              timings[messageId] = { start: timings[messageId]?.start ?? timestamp, end: timestamp }
            }
            publishTimings()
          },
          onCustomEvent: ({ event }) => {
            if (!mounted || event.name !== "bash_output" || !event.value || typeof event.value !== "object") return
            const value = event.value as Record<string, unknown>
            if (
              typeof value.command_id !== "string" ||
              typeof value.chunk !== "string" ||
              typeof value.stream !== "string" ||
              typeof value.sequence !== "number"
            )
              return
            const { command_id: commandId, chunk, stream, sequence } = value
            setLogs((previous) => ({
              ...previous,
              [commandId]: {
                commandId,
                lines: { ...previous[commandId]?.lines, [`${stream}:${sequence}`]: { stream, chunk, sequence } },
              },
            }))
          },
          onMessagesChanged: ({ messages }) => {
            if (!mounted) return
            setMessages([...messages])
            if (messages.slice(initialMessageCount).some(isModelOutput)) {
              setProcessing(false)
              setStarted(true)
            }
          },
          onRunErrorEvent: ({ event }) => {
            stopped = event.code === "RunCancelled"
          },
        },
      )
      .then(async () => {
        if (!mounted) return
        await Promise.all([
          query.invalidateQueries({ queryKey: agentsConversationsQueryKey() }),
          query.invalidateQueries({ queryKey: agentsEnvironmentsQueryKey() }),
          query.invalidateQueries({ queryKey: agentsMessagesQueryKey({ path: { conversation_id: conversationId } }) }),
          query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { conversation_id: conversationId } }) }),
          query.invalidateQueries({ queryKey: notificationsListNotificationsQueryKey() }),
        ])
      })
      .catch((reason) => {
        if (mounted && !stopped) setError(reason instanceof Error ? reason.message : "Unable to connect to the agent")
        if (mounted) {
          query.invalidateQueries({ queryKey: agentsConversationsQueryKey() })
          query.invalidateQueries({ queryKey: agentsEnvironmentsQueryKey() })
          query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { conversation_id: conversationId } }) })
          query.invalidateQueries({ queryKey: notificationsListNotificationsQueryKey() })
        }
      })
      .finally(() => {
        if (!mounted) return
        const endedAt = Date.now()
        let changed = false
        for (const timing of Object.values(timings)) {
          if (!timing.end) {
            timing.end = endedAt
            changed = true
          }
        }
        if (changed) publishTimings()
        setStreaming(false)
        setBusy(false)
      })
    return () => {
      mounted = false
      client.abortRun()
    }
  }, [runId, prompt, conversationId, ready, query, retry])
  return {
    messages,
    logs: Object.values(logs),
    reasoningTimes,
    busy: !!runId && busy,
    processing: !!runId && processing,
    started: !!runId && started,
    streaming: !!runId && streaming,
    error,
    reconnect: () => setRetry((value) => value + 1),
  }
}
