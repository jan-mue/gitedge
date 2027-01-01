import { mkdtemp, rm } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import * as Sentry from "@sentry/bun"
import { expect, test } from "vitest"
import { launch } from "../../../actions-runner/src/job-lifecycle.ts"
import { initTelemetry } from "../../../actions-runner/src/telemetry.ts"
import { manifestFixture } from "./test-helpers.ts"

test("reports runner stage timings without collecting workflow output, secrets or expected step errors", async () => {
  const envelopes: string[] = []
  initTelemetry("actions-runner", {
    dsn: "https://public@example.invalid/1",
    environment: "test",
    transport: () => ({
      send: async (envelope) => {
        envelopes.push(JSON.stringify(envelope))
        return { statusCode: 200 }
      },
      flush: async () => true,
    }),
  })
  const root = await mkdtemp(join(tmpdir(), "gitedge-telemetry-"))
  try {
    const manifest = await manifestFixture({
      workflow: `on: workflow_dispatch
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - name: private-step-name
        run: echo private-step-output; exit 1
`,
      job: "test",
      secrets: { TOKEN: "private-runner-secret" },
      env: { GITHUB_RUN_ID: "1" },
    })
    const { code, result } = await launch(manifest, { root })
    expect(code).toBe(1)
    expect(result.status).toBe("failure")
    expect(await Sentry.flush(2000)).toBe(true)
    const telemetry = envelopes.join("\n")
    expect(telemetry).toContain("Run Actions job")
    expect(telemetry).toContain("Execute Actions step")
    expect(telemetry).toContain("Export artifacts")
    expect(telemetry).toContain("gitedge.job.status")
    expect(telemetry).toContain("failure")
    expect(telemetry).not.toContain('"type":"event"')
    expect(telemetry).not.toContain("private-")
  } finally {
    await Sentry.close(2000)
    await rm(root, { recursive: true, force: true })
  }
})
