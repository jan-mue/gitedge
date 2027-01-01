import * as Sentry from "@sentry/bun"
import { handleCompile } from "../src/handler.ts"
import { initTelemetry } from "../src/telemetry.ts"

initTelemetry({
  dsn: Bun.env.SENTRY_DSN,
  environment: Bun.env.VERCEL_ENV,
  release: Bun.env.VERCEL_GIT_COMMIT_SHA,
  sampleRate: Bun.env.SENTRY_SAMPLE_RATE,
})

Bun.serve({
  async fetch(request: Request) {
    try {
      return await handleCompile(request)
    } finally {
      // A serverless invocation can be frozen immediately after responding.
      if (Sentry.isEnabled()) await Sentry.flush(1000)
    }
  },
})
