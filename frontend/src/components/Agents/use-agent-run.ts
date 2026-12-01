import { HttpAgent, type Message } from "@ag-ui/client"
import { EventType } from "@ag-ui/core"
import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useRef, useState } from "react"
import {
  agentsEnvironmentsQueryKey,
  agentsMessagesQueryKey,
  agentsNotificationsQueryKey,
  agentsRunsQueryKey,
  agentsSessionsQueryKey,
} from "@/client/@tanstack/react-query.gen"
import { agentHeaders, agentsBase, type RunPublic } from "./api"
import { durableAgentStream } from "./durable-stream"

export type CommandLog = {
  commandId: string
  lines: Record<string, { stream: string; chunk: string; sequence: number }>
}

export type ReasoningTiming = { start: number; end?: number }

export const useAgentRun = (sessionId: string, run: RunPublic | undefined, history: Message[], ready: boolean) => {
  const query = useQueryClient()
  const initial = useRef(history)
  initial.current = history
  const [messages, setMessages] = useState<Message[]>([])
  const [logs, setLogs] = useState<Record<string, CommandLog>>({})
  const [reasoningTimes, setReasoningTimes] = useState<Record<string, ReasoningTiming>>({})
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState(0)
  const runId = run?.id
  const prompt = run?.prompt
  // biome-ignore lint/correctness/useExhaustiveDependencies(retry): explicitly restart the same subscription on reconnect
  useEffect(() => {
    if (!runId || !ready) return
    let mounted = true
    let stopped = false
    setBusy(true)
    setError("")
    const timings: Record<string, ReasoningTiming> = {}
    let latestTimestamp: number | undefined
    const publishTimings = () =>
      setReasoningTimes(Object.fromEntries(Object.entries(timings).map(([id, timing]) => [id, { ...timing }])))
    const client = new HttpAgent({
      url: `${agentsBase}/runs/${runId}/events`,
      threadId: sessionId,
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
            const timestamp = typeof event.timestamp === "number" ? event.timestamp : undefined
            if (timestamp !== undefined) latestTimestamp = timestamp
            if (event.type !== EventType.REASONING_MESSAGE_START && event.type !== EventType.REASONING_MESSAGE_END)
              return
            const messageId = "messageId" in event && typeof event.messageId === "string" ? event.messageId : undefined
            if (!messageId) return
            if (event.type === EventType.REASONING_MESSAGE_START) {
              timings[messageId] = { start: timestamp ?? Date.now() }
            } else {
              const start = timings[messageId]?.start ?? timestamp ?? Date.now()
              timings[messageId] = { start, end: timestamp ?? Date.now() }
            }
            publishTimings()
          },
          onMessagesChanged: ({ messages }) => {
            if (mounted) setMessages([...messages])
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
          onRunErrorEvent: ({ event }) => {
            stopped = event.code === "AgentRunCancelledError"
          },
        },
      )
      .then(async () => {
        if (!mounted) return
        await Promise.all([
          query.invalidateQueries({ queryKey: agentsEnvironmentsQueryKey() }),
          query.invalidateQueries({ queryKey: agentsSessionsQueryKey() }),
          query.invalidateQueries({ queryKey: agentsMessagesQueryKey({ path: { session_id: sessionId } }) }),
          query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { session_id: sessionId } }) }),
          query.invalidateQueries({ queryKey: agentsNotificationsQueryKey() }),
        ])
      })
      .catch((reason) => {
        if (mounted && !stopped) setError(reason instanceof Error ? reason.message : "Unable to connect to the agent")
        if (mounted) {
          query.invalidateQueries({ queryKey: agentsSessionsQueryKey() })
          query.invalidateQueries({ queryKey: agentsRunsQueryKey({ path: { session_id: sessionId } }) })
        }
      })
      .finally(() => {
        if (!mounted) return
        const endedAt = latestTimestamp ?? Date.now()
        let changed = false
        for (const timing of Object.values(timings)) {
          if (!timing.end) {
            timing.end = endedAt
            changed = true
          }
        }
        if (changed) publishTimings()
        setBusy(false)
      })
    return () => {
      mounted = false
      client.abortRun()
    }
  }, [runId, prompt, sessionId, ready, query, retry])
  return {
    messages,
    logs: Object.values(logs),
    reasoningTimes,
    busy: !!runId && busy,
    error,
    reconnect: () => setRetry((value) => value + 1),
  }
}
