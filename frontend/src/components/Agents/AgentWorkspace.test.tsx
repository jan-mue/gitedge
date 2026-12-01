import { HttpResponse } from "msw"
import { describe, expect, test, vi } from "vitest"
import type { CredentialPublic } from "@/client"
import {
  handleAgentsCredentials,
  handleAgentsDeleteSession,
  handleAgentsEnvironments,
  handleAgentsModels,
  handleAgentsProviders,
  handleAgentsRemoveCredentials,
  handleAgentsSaveCredentials,
  handleAgentsSessions,
} from "@/client/msw.gen"
import { server } from "@/test/server"
import { render, screen, waitFor, within } from "@/test/test-utils"
import { AgentWorkspace } from "./AgentWorkspace"

const routerSearch = vi.hoisted(() => ({ session: undefined as string | undefined }))
vi.mock("@tanstack/react-router", () => ({ useNavigate: () => vi.fn(), useSearch: () => routerSearch }))

const models = [
  "ollama:local",
  "opencode-zen:hy4-flash-free",
  "opencode-zen:gpt-6.2-sol",
  "opencode-go:hungerg-free",
  "opencode-go:minimax-m3",
  "opencode-go:gemini-4-argon",
]

const workspaceHandlers = () => {
  server.use(
    handleAgentsEnvironments({ body: [] }),
    handleAgentsSessions({ body: [] }),
    handleAgentsModels({ body: models }),
  )
}

describe("OpenCode workspace model discovery", () => {
  test("lists API models and lets the user select free Zen and Go models", async () => {
    workspaceHandlers()
    const { user } = render(<AgentWorkspace />)
    const trigger = screen.getByRole("button", { name: "Model" })
    await waitFor(() => expect(trigger).toHaveTextContent("Local"))
    for (const [value, label] of [
      ["opencode-zen:hy4-flash-free", "Hy4 Flash Free"],
      ["opencode-go:hungerg-free", "Hungerg Free"],
    ]) {
      await user.click(trigger)
      await user.click(await screen.findByRole("menuitemradio", { name: label }))
      expect(trigger).toHaveTextContent(label)
      if (value.startsWith("opencode-zen:")) {
        expect(
          screen.getByText("Free Zen models are restricted to the OpenCode client. They cannot be used from GitEdge."),
        ).toBeInTheDocument()
      } else {
        expect(
          screen.queryByText(
            "Free Zen models are restricted to the OpenCode client. They cannot be used from GitEdge.",
          ),
        ).not.toBeInTheDocument()
      }
    }
  })

  test("saves and removes an OpenCode connection without displaying the secret", async () => {
    workspaceHandlers()
    let connections: CredentialPublic[] = []
    const submitted: unknown[] = []
    server.use(
      handleAgentsProviders({
        body: [
          { provider: "openai", label: "OpenAI", auth: "key" },
          { provider: "opencode-zen", label: "OpenCode Zen", auth: "key" },
          { provider: "opencode-go", label: "OpenCode Go", auth: "key" },
        ],
      }),
      handleAgentsCredentials(() => HttpResponse.json(connections)),
      handleAgentsSaveCredentials(async ({ request, params }) => {
        submitted.push({ provider: params.provider, body: await request.json() })
        connections = [{ provider: "opencode-zen", label: "Free OpenCode" }]
        return HttpResponse.json(connections[0])
      }),
      handleAgentsRemoveCredentials(() => {
        connections = []
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { user } = render(<AgentWorkspace />)
    await user.click(screen.getByRole("button", { name: "AI credentials" }))
    await user.click(screen.getByRole("combobox", { name: "Provider" }))
    await user.click(await screen.findByRole("option", { name: "OpenCode Zen" }))
    await user.type(screen.getByLabelText("Connection label"), "Free OpenCode")
    const secret = screen.getByLabelText("API key", { exact: true })
    expect(secret).toHaveAttribute("type", "password")
    await user.type(secret, "unit-test-key")
    await user.click(screen.getByRole("button", { name: "Save connection" }))
    await screen.findByRole("button", { name: "Remove Free OpenCode" })
    expect(submitted).toEqual([{ provider: "opencode-zen", body: { label: "Free OpenCode", secret: "unit-test-key" } }])
    expect(secret).toHaveValue("")
    expect(screen.queryByText("unit-test-key")).not.toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Remove Free OpenCode" }))
    await waitFor(() => expect(screen.queryByRole("button", { name: "Remove Free OpenCode" })).not.toBeInTheDocument())
  })

  test("deletes a conversation after confirmation", async () => {
    const sessionId = "11111111-1111-4111-8111-111111111111"
    routerSearch.session = sessionId
    const deleted: string[] = []
    server.use(
      handleAgentsEnvironments({ body: [] }),
      handleAgentsModels({ body: models }),
      handleAgentsSessions(() =>
        HttpResponse.json(
          deleted.length
            ? []
            : [
                {
                  id: sessionId,
                  environment_id: "22222222-2222-4222-8222-222222222222",
                  title: "Old conversation",
                  kind: "coding",
                  pinned: false,
                  archived: false,
                  active_run: null,
                },
              ],
        ),
      ),
      handleAgentsDeleteSession(({ params }) => {
        deleted.push(params.session_id)
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { user } = render(<AgentWorkspace />)
    await user.click(await screen.findByRole("button", { name: "Old conversation" }))
    await user.click(screen.getByRole("button", { name: "Delete chat" }))
    const dialog = await screen.findByRole("dialog", { name: "Delete chat?" })
    await user.click(within(dialog).getByRole("button", { name: "Delete chat" }))
    await waitFor(() => expect(screen.queryByRole("button", { name: "Old conversation" })).not.toBeInTheDocument())
    expect(deleted).toEqual([sessionId])
    routerSearch.session = undefined
  })
})
