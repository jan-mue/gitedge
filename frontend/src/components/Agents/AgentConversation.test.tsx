import type { Message } from "@ag-ui/client"
import { describe, expect, test, vi } from "vitest"
import { handleAgentsMessages, handleAgentsRuns } from "@/client/msw.gen"
import { server } from "@/test/server"
import { act, render, screen, waitFor } from "@/test/test-utils"
import { AgentConversation } from "./AgentConversation"
import type { RunPublic } from "./api"

type Subscribers = {
  onEvent?: (params: { event: { type: string } }) => void
  onMessagesChanged?: (params: { messages: Message[] }) => void
}

const client = vi.hoisted(() => ({
  subscribers: undefined as Subscribers | undefined,
  runAgent: vi.fn((_input: unknown, _subscribers: Subscribers) => new Promise<void>(() => {})),
  abortRun: vi.fn(),
}))

vi.mock("@ag-ui/client", () => ({
  HttpAgent: class {
    messages: Message[]

    constructor({ initialMessages }: { initialMessages: Message[] }) {
      this.messages = initialMessages
    }

    runAgent = (input: unknown, subscribers: Subscribers) => {
      client.subscribers = subscribers
      return client.runAgent(input, subscribers)
    }

    abortRun = client.abortRun
  },
}))

const activeRun: RunPublic = {
  id: "run-1",
  conversation_id: "conversation-1",
  status: "running",
  invocation_id: null,
  error: null,
  prompt: "Hello",
  model: "ollama:test",
  reasoning_effort: "high",
  created_at: "2026-11-19T00:00:00Z",
  finished_at: null,
}

describe("agent conversation run status", () => {
  test("shows processing input after queueing and hides it once the model responds", async () => {
    server.use(handleAgentsMessages({ body: [] }), handleAgentsRuns({ body: [activeRun] }))
    render(
      <AgentConversation
        conversationId="conversation-1"
        model="ollama:test"
        models={[]}
        reasoningEffort="high"
        onModelChange={vi.fn()}
        onReasoningEffortChange={vi.fn()}
      />,
    )

    expect(await screen.findByText("Queueing run…")).toBeInTheDocument()
    await waitFor(() => expect(client.runAgent).toHaveBeenCalledOnce())

    act(() => client.subscribers?.onEvent?.({ event: { type: "RUN_STARTED" } }))
    expect(screen.getByText("Processing input…")).toBeInTheDocument()

    const user: Message = { id: "user-run-1", role: "user", content: "Hello" }
    const activity: Message = {
      id: "activity-1",
      role: "activity",
      activityType: "pydantic_ai_model_settings_delta",
      content: { settings: { thinking: "high" } },
    }
    const reasoning: Message = { id: "reasoning-1", role: "reasoning", content: "" }
    const publish = (messages: Message[]) => act(() => client.subscribers?.onMessagesChanged?.({ messages }))

    // Activity snapshots are bookkeeping, not model output.
    publish([user, activity])
    expect(screen.getByText("Processing input…")).toBeInTheDocument()

    // A reasoning span means the model has started thinking, even before its first token.
    publish([user, activity, reasoning])
    expect(screen.queryByText("Processing input…")).not.toBeInTheDocument()
    expect(screen.queryByText("Queueing run…")).not.toBeInTheDocument()
    expect(screen.getByText("Thinking")).toBeInTheDocument()

    publish([user, activity, { ...reasoning, content: "Let me think" }])
    expect(screen.getByText("Thinking")).toBeInTheDocument()
  })
})
