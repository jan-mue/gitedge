import { HttpResponse } from "msw"
import { describe, expect, test } from "vitest"
import { handleAgentsCredentials, handleAgentsProviders, handleAgentsSaveCredentials } from "@/client/msw.gen"
import { server } from "@/test/server"
import { render, screen, waitFor } from "@/test/test-utils"
import { CredentialDialog } from "./CredentialDialog"

describe("credential dialog", () => {
  test("saves an Ollama endpoint", async () => {
    let submitted: unknown
    server.use(
      handleAgentsProviders({
        body: [
          {
            provider: "ollama",
            label: "Ollama",
            requires_base_url: true,
            secret_required: false,
            default_base_url: "http://localhost:11434/v1",
          },
        ],
      }),
      handleAgentsCredentials({ body: [] }),
      handleAgentsSaveCredentials(async ({ request, params }) => {
        submitted = await request.json()
        return HttpResponse.json({
          provider: params.provider,
          label: "Local Ollama",
          base_url: "http://localhost:11434/v1",
        })
      }),
    )
    const { user } = render(<CredentialDialog open onOpenChange={() => undefined} />)

    await user.type(await screen.findByLabelText("Connection label"), "Local Ollama")
    await user.click(screen.getByRole("button", { name: "Save connection" }))

    await waitFor(() =>
      expect(submitted).toEqual({ label: "Local Ollama", base_url: "http://localhost:11434/v1", secret: null }),
    )
  })
})
