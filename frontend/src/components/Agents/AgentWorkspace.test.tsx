import { HttpResponse } from "msw"
import { describe, expect, test, vi } from "vitest"
import {
  handleAgentsConversations,
  handleAgentsCreateConversation,
  handleAgentsDeleteConversation,
  handleAgentsEnvironments,
  handleAgentsMessages,
  handleAgentsModels,
  handleAgentsRuns,
  handleAgentsSubmit,
  handleRepositoriesListRepositories,
} from "@/client/msw.gen"
import { server } from "@/test/server"
import { render, screen, waitFor, within } from "@/test/test-utils"
import { AgentWorkspace } from "./AgentWorkspace"

const routerSearch = vi.hoisted(() => ({ conversation: undefined as string | undefined }))
vi.mock("@tanstack/react-router", () => ({ useNavigate: () => vi.fn(), useSearch: () => routerSearch }))

const conversationId = "11111111-1111-4111-8111-111111111111"
const environmentId = "33333333-3333-4333-8333-333333333333"
const models = ["ollama:qwen2.5:0.5b", "ollama:qwen3.6:35b-a3b", "opencode-go:kimi-k2", "opencode-zen:gpt-5"]
const environments = [
  {
    id: environmentId,
    name: "Test environment",
    snapshot_id: "snapshot",
    setup_script: "",
    instructions: "",
    repositories: ["admin/repo"],
  },
]
const repositories = { data: [], count: 0 }

describe("agent workspace", () => {
  test("lists the account's configured models", async () => {
    routerSearch.conversation = undefined
    server.use(
      handleAgentsConversations({ body: [] }),
      handleAgentsModels({ body: models }),
      handleAgentsEnvironments({ body: environments }),
      handleRepositoriesListRepositories({ body: repositories }),
    )
    const { user } = render(<AgentWorkspace />)
    const trigger = screen.getByRole("button", { name: "Model and reasoning" })
    await waitFor(() => expect(trigger).toHaveTextContent("Qwen2.5 0.5b"))
    await user.click(trigger)
    expect(await screen.findByRole("option", { name: "Qwen3.6 35b A3b" })).toBeInTheDocument()
    expect(screen.getByRole("radio", { name: "None" })).toBeInTheDocument()
    expect(screen.getByRole("radio", { name: "High" })).toBeChecked()
  })

  test("groups models by provider and filters them", async () => {
    routerSearch.conversation = undefined
    server.use(
      handleAgentsConversations({ body: [] }),
      handleAgentsModels({ body: models }),
      handleAgentsEnvironments({ body: environments }),
      handleRepositoriesListRepositories({ body: repositories }),
    )
    const { user } = render(<AgentWorkspace />)
    await user.click(screen.getByRole("button", { name: "Model and reasoning" }))
    expect(await screen.findByRole("group", { name: "OpenCode Go" })).toBeInTheDocument()
    expect(screen.getByRole("group", { name: "OpenCode Zen" })).toBeInTheDocument()
    expect(screen.getByRole("group", { name: "Ollama" })).toBeInTheDocument()

    await user.type(screen.getByRole("textbox", { name: "Search models" }), "kimi")
    expect(screen.getByRole("group", { name: "OpenCode Go" })).toBeInTheDocument()
    expect(screen.getByRole("option", { name: "Kimi K2" })).toBeInTheDocument()
    expect(screen.queryByRole("group", { name: "OpenCode Zen" })).not.toBeInTheDocument()
    expect(screen.queryByRole("group", { name: "Ollama" })).not.toBeInTheDocument()

    await user.clear(screen.getByRole("textbox", { name: "Search models" }))
    await user.type(screen.getByRole("textbox", { name: "Search models" }), "ollama")
    expect(screen.getByRole("group", { name: "Ollama" })).toBeInTheDocument()
    expect(screen.getByRole("option", { name: "Qwen2.5 0.5b" })).toBeInTheDocument()
    expect(screen.getByRole("option", { name: "Qwen3.6 35b A3b" })).toBeInTheDocument()
    expect(screen.queryByRole("group", { name: "OpenCode Go" })).not.toBeInTheDocument()

    await user.clear(screen.getByRole("textbox", { name: "Search models" }))
    await user.type(screen.getByRole("textbox", { name: "Search models" }), "not-a-model")
    expect(screen.getByRole("status")).toHaveTextContent("No models found")
  })

  test("creates a chat and submits its first run", async () => {
    routerSearch.conversation = undefined
    const submitted: unknown[] = []
    server.use(
      handleAgentsConversations({ body: [] }),
      handleAgentsModels({ body: models }),
      handleAgentsEnvironments({ body: environments }),
      handleRepositoriesListRepositories({ body: repositories }),
      handleAgentsCreateConversation(() =>
        HttpResponse.json(
          {
            id: conversationId,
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
            conversation_id: conversationId,
            status: "pending",
            invocation_id: null,
            error: null,
            prompt: "Hello",
            model: models[0],
            reasoning_effort: "low",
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
    await user.click(screen.getByRole("button", { name: "Model and reasoning" }))
    await user.click(await screen.findByRole("radio", { name: "Low" }))
    await user.type(screen.getByLabelText("Message agent"), "Hello")
    await user.click(screen.getByRole("button", { name: "Send message" }))
    await waitFor(() => expect(submitted).toHaveLength(1))
    expect(submitted[0]).toMatchObject({ prompt: "Hello", model: models[0], reasoning_effort: "low" })
  })

  test("keeps repository membership read-only when editing setup", async () => {
    routerSearch.conversation = undefined
    server.use(
      handleAgentsConversations({ body: [] }),
      handleAgentsModels({ body: models }),
      handleAgentsEnvironments({ body: environments }),
    )
    const { user } = render(<AgentWorkspace />)
    await user.click(await screen.findByRole("button", { name: "Edit environment" }))
    const dialog = within(await screen.findByRole("dialog"))
    expect(await dialog.findByText("admin/repo")).toBeVisible()
    expect(dialog.queryByRole("checkbox")).not.toBeInTheDocument()
    expect(dialog.getByLabelText("Setup script")).toBeEnabled()
  })

  test("retains a draft while choosing an environment", async () => {
    routerSearch.conversation = undefined
    server.use(
      handleAgentsConversations({ body: [] }),
      handleAgentsModels({ body: models }),
      handleAgentsEnvironments({ body: [] }),
    )
    const { user } = render(<AgentWorkspace />)
    const input = screen.getByLabelText("Message agent")
    await user.type(input, "Review this branch")
    await user.click(screen.getByRole("button", { name: "Send message" }))
    expect(await screen.findByRole("dialog", { name: "Select an environment" })).toBeVisible()
    await user.keyboard("{Escape}")
    expect(input).toHaveValue("Review this branch")
  })

  test("deletes a conversation after confirmation", async () => {
    routerSearch.conversation = conversationId
    const deleted: string[] = []
    server.use(
      handleAgentsModels({ body: models }),
      handleAgentsEnvironments({ body: [] }),
      handleRepositoriesListRepositories({ body: repositories }),
      handleAgentsConversations(() =>
        HttpResponse.json(
          deleted.length
            ? []
            : [
                {
                  id: conversationId,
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
      handleAgentsDeleteConversation(({ params }) => {
        deleted.push(params.conversation_id)
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { user } = render(<AgentWorkspace />)
    await user.click(await screen.findByRole("button", { name: "Delete chat" }))
    const dialog = await screen.findByRole("dialog", { name: "Delete chat?" })
    await user.click(within(dialog).getByRole("button", { name: "Delete chat" }))
    await waitFor(() => expect(deleted).toEqual([conversationId]))
    routerSearch.conversation = undefined
  })
})
