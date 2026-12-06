import { HttpResponse } from "msw"
import { describe, expect, test } from "vitest"
import { handleAgentsCredentials, handleAgentsProviders, handleAgentsSaveCredentials } from "@/client/msw.gen"
import { server } from "@/test/server"
import { render, screen, waitFor } from "@/test/test-utils"
import { CredentialDialog } from "./CredentialDialog"

describe("credential dialog", () => {
  test("shows Ollama as a managed entry and saves an OpenCode key", async () => {
    let submitted: unknown
    server.use(
      handleAgentsProviders({
        body: [
          {
            provider: "opencode-zen",
            label: "OpenCode Zen",
            editable: true,
            secret_required: true,
          },
          {
            provider: "ollama",
            label: "Ollama",
            editable: false,
            secret_required: false,
          },
        ],
      }),
      handleAgentsCredentials({
        body: [
          {
            provider: "ollama",
            label: "Ollama",
            base_url: "http://localhost:11434/v1",
            editable: false,
          },
        ],
      }),
      handleAgentsSaveCredentials(async ({ request, params }) => {
        submitted = await request.json()
        return HttpResponse.json({
          provider: params.provider,
          label: "My Zen key",
          base_url: null,
          editable: true,
        })
      }),
    )
    const { user } = render(<CredentialDialog open onOpenChange={() => undefined} />)

    expect(await screen.findByText("Managed")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Remove Ollama" })).not.toBeInTheDocument()

    const label = await screen.findByLabelText("Connection label")
    await waitFor(() => expect(label).toHaveValue("OpenCode Zen"))
    await user.clear(label)
    await user.type(label, "My Zen key")
    await user.type(screen.getByLabelText("API key"), "test-key")
    await user.click(screen.getByRole("button", { name: "Save connection" }))

    await waitFor(() => expect(submitted).toEqual({ label: "My Zen key", secret: "test-key" }))
  })
})
