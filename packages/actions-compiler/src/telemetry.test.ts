import { initTelemetry } from "@gitedge/actions-runner/telemetry"
import * as Sentry from "@sentry/bun"
import { expect, test } from "vitest"
import { handleCompile } from "./handler"

test("reports compiler spans and unexpected errors without collecting workflow contents or credentials", async () => {
  const envelopes: string[] = []
  initTelemetry("actions-compiler", {
    dsn: "https://public@example.invalid/1",
    environment: "test",
    sampleRate: "1",
    transport: () => ({
      send: async (envelope) => {
        envelopes.push(JSON.stringify(envelope))
        return { statusCode: 200 }
      },
      flush: async () => true,
    }),
  })
  const request = (source: string) =>
    new Request("https://compiler.example.invalid/api/compile?private-query-value", {
      method: "POST",
      headers: { "x-vercel-trusted-oidc-idp-token": "private-token-value" },
      body: JSON.stringify({
        version: 1,
        filename: "private-filename.yaml",
        source,
        event: { name: "push", ref: "refs/heads/main" },
      }),
    })
  try {
    expect((await handleCompile(request("private-workflow-source"), async () => false)).status).toBe(401)
    expect((await handleCompile(request("private-workflow-source"), async () => true)).status).toBe(422)
    const source =
      "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo private-workflow-source\n"
    expect((await handleCompile(request(source), async () => true)).status).toBe(200)
    expect(await Sentry.flush(2000)).toBe(true)
    expect(envelopes.join("\n")).toContain("Compile workflow")
    expect(envelopes.join("\n")).toContain("POST /api/compile")
    expect(envelopes.join("\n")).not.toContain('"type":"event"')
    expect(
      (
        await handleCompile(request(source), async () => {
          throw new Error("private-authentication-error")
        })
      ).status,
    ).toBe(500)
    const traceId = "12345678901234567890123456789012"
    const failedRequest = new Request("https://compiler.example.invalid/api/compile", {
      method: "POST",
      headers: {
        "sentry-trace": `${traceId}-1234567890123456-1`,
        baggage: `sentry-trace_id=${traceId},sentry-user_segment=private-segment,sentry-release=private-release`,
      },
      body: new ReadableStream({
        start(controller) {
          controller.error(new Error("private-request-body"))
        },
      }),
    })
    expect((await handleCompile(failedRequest, async () => true)).status).toBe(500)
    expect(await Sentry.flush(2000)).toBe(true)
    const telemetry = envelopes.join("\n")
    expect(telemetry).toContain(traceId)
    expect(telemetry).toContain('"type":"event"')
    expect(telemetry).toContain("Workflow compiler internal failure")
    expect(telemetry).not.toContain("private-")
  } finally {
    await Sentry.close(2000)
  }
})

test.each([
  [undefined, 1],
  ["", 1],
  ["   ", 1],
  ["0", 0],
  ["0.5", 0.5],
] as const)("uses the expected sample rate for %s", async (sampleRate, expected) => {
  initTelemetry("actions-compiler", {
    dsn: "https://public@example.invalid/1",
    sampleRate,
    transport: () => ({ send: async () => ({ statusCode: 200 }), flush: async () => true }),
  })
  try {
    expect(Sentry.getClient()?.getOptions().tracesSampleRate).toBe(expected)
  } finally {
    await Sentry.close(2000)
  }
})

test.each(["invalid", "-0.1", "1.1", "Infinity", "NaN"])("rejects an invalid sample rate %s", (sampleRate) => {
  expect(() => initTelemetry("actions-compiler", { dsn: "https://public@example.invalid/1", sampleRate })).toThrow(
    RangeError,
  )
})
