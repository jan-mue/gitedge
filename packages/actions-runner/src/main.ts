#!/usr/bin/env bun
import { inflateSync } from "node:zlib"
import * as Sentry from "@sentry/bun"
import { jobSchema } from "./domain/job.ts"
import { launch } from "./job-lifecycle.ts"
import { TRANSFER_LIMIT } from "./runtime/files.ts"
import { captureInternalError, initTelemetry } from "./telemetry.ts"

async function main(): Promise<void> {
  process.umask(0o077)
  const root = Bun.env.GITEDGE_JOB_ROOT || "/gitedge"
  const encoded = Bun.env.GITEDGE_JOB
  const descriptor = encoded
    ? Bun.env.GITEDGE_JOB_ENCODING === "deflate"
      ? inflateSync(Buffer.from(encoded, "base64"), { maxOutputLength: TRANSFER_LIMIT }).toString()
      : encoded
    : await Bun.file(`${root}/job.json`).text()
  if (!encoded) await Bun.file(`${root}/job.json`).delete()
  const input = jobSchema.parse(JSON.parse(descriptor))
  const restoreUrl = Bun.env.GITEDGE_RESTORE_URL || input.restore_url
  for (const key of ["GITEDGE_JOB", "GITEDGE_JOB_ENCODING", "GITEDGE_RESTORE_URL", "GITEDGE_JOB_ROOT"])
    delete Bun.env[key]
  const controller = new AbortController()
  process.once("SIGTERM", () => controller.abort())
  process.once("SIGINT", () => controller.abort())
  process.exitCode = (await launch(input, { root, restoreUrl, signal: controller.signal })).code
}

async function runMain(): Promise<void> {
  initTelemetry("actions-runner", {
    dsn: Bun.env.GITEDGE_RUNNER_SENTRY_DSN,
    environment: Bun.env.GITEDGE_RUNNER_SENTRY_ENVIRONMENT,
    release: Bun.env.GITEDGE_RUNNER_SENTRY_RELEASE,
    sampleRate: Bun.env.GITEDGE_RUNNER_SENTRY_SAMPLE_RATE,
  })
  for (const key of Object.keys(Bun.env)) if (key.startsWith("GITEDGE_RUNNER_SENTRY_")) delete Bun.env[key]
  try {
    await main()
  } catch (error) {
    captureInternalError(error, "Actions launcher internal failure")
    throw error
  } finally {
    if (Sentry.isEnabled()) await Sentry.flush(2000)
  }
}

if (import.meta.main) void runMain()
