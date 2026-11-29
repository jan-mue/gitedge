import { HttpResponse } from "msw"
import { describe, expect, test, vi } from "vitest"
import {
  handleAgentsCreateSession,
  handleAgentsDeleteSession,
  handleAgentsMessages,
  handleAgentsModels,
  handleAgentsRuns,
  handleAgentsSessions,
  handleAgentsSubmit,
} from "@/client/msw.gen"
import { server } from "@/test/server"
import { render, screen, waitFor, within } from "@/test/test-utils"
import { AgentWorkspace } from "./AgentWorkspace"

const routerSearch = vi.hoisted(() => ({ session: undefined as string | undefined }))
vi.mock("@tanstack/react-router", () => ({ useNavigate: () => vi.fn(), useSearch: () => routerSearch }))

const sessionId = "11111111-1111-4111-8111-111111111111"
const models = ["ollama:qwen2.5:0.5b", "ollama:qwen3.6:35b-a3b"]

describe("agent workspace", () => {
  test("lists only configured Ollama models", async () => {
    routerSearch.session = undefined
    server.use(handleAgentsSessions({ body: [] }), handleAgentsModels({ body: models }))
    const { user } = render(<AgentWorkspace />)
    const trigger = screen.getByRole("button", { name: "Model" })
    await waitFor(() => expect(trigger).toHaveTextContent("Qwen2.5 0.5b"))
    await user.click(trigger)
    expect(await screen.findByRole("menuitemradio", { name: "Qwen3.6 35b A3b" })).toBeInTheDocument()
  })

  test("creates a chat and submits its first turn", async () => {
    routerSearch.session = undefined
    const submitted: unknown[] = []
    server.use(
      handleAgentsSessions({ body: [] }),
      handleAgentsModels({ body: models }),
      handleAgentsCreateSession(() =>
        HttpResponse.json(
          {
            id: sessionId,
            title: "Hello",
            pinned: false,
            archived: false,
            active_run: null,
          },
          { status: 201 },
        ),
      ),
      handleAgentsSubmit(async ({ request }) => {
        submitted.push(await request.json())
        return HttpResponse.json(
          {
            id: "22222222-2222-4222-8222-222222222222",
            session_id: sessionId,
            status: "pending",
            invocation_id: null,
            error: null,
            prompt: "Hello",
            model: models[0],
            created_at: "2026-11-19T00:00:00Z",
            finished_at: null,
          },
          { status: 202 },
        )
      }),
      handleAgentsMessages({ body: [] }),
      handleAgentsRuns({ body: [] }),
    )
    const { user } = render(<AgentWorkspace />)
    await user.type(screen.getByLabelText("Message agent"), "Hello")
    await user.click(screen.getByRole("button", { name: "Send message" }))
    await waitFor(() => expect(submitted).toHaveLength(1))
    expect(submitted[0]).toMatchObject({ prompt: "Hello", model: models[0] })
  })

  test("deletes a conversation after confirmation", async () => {
    routerSearch.session = sessionId
    const deleted: string[] = []
    server.use(
      handleAgentsModels({ body: models }),
      handleAgentsSessions(() =>
        HttpResponse.json(
          deleted.length
            ? []
            : [
                {
                  id: sessionId,
                  title: "Old conversation",
                  pinned: false,
                  archived: false,
                  active_run: null,
                },
              ],
        ),
      ),
      handleAgentsMessages({ body: [] }),
      handleAgentsRuns({ body: [] }),
      handleAgentsDeleteSession(({ params }) => {
        deleted.push(params.session_id)
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { user } = render(<AgentWorkspace />)
    await user.click(await screen.findByRole("button", { name: "Delete chat" }))
    const dialog = await screen.findByRole("dialog", { name: "Delete chat?" })
    await user.click(within(dialog).getByRole("button", { name: "Delete chat" }))
    await waitFor(() => expect(deleted).toEqual([sessionId]))
    routerSearch.session = undefined
  })
})
