import * as Sentry from "@sentry/react"
import { createRootRoute, createRouter } from "@tanstack/react-router"
import { afterEach, describe, expect, test, vi } from "vitest"
import { initSentry } from "./instrument"

vi.mock("@sentry/react", () => ({
  init: vi.fn(),
  tanstackRouterBrowserTracingIntegration: vi.fn(),
  consoleLoggingIntegration: vi.fn(),
  replayIntegration: vi.fn(),
}))

const commit = "0123456789abcdef0123456789abcdef01234567"

afterEach(() => {
  vi.unstubAllEnvs()
})

describe("initSentry", () => {
  test.each([
    [undefined, commit, commit],
    ["homelab-1.0", commit, "homelab-1.0"],
    ["homelab-1.0", undefined, "homelab-1.0"],
    [undefined, undefined, undefined],
    ["", "", undefined],
  ])("sets the release for explicit version %s and commit %s", (explicit, sha, release) => {
    vi.stubEnv("VITE_SENTRY_DSN", "https://public@example.invalid/1")
    vi.stubEnv("VITE_SENTRY_RELEASE", explicit)
    vi.stubEnv("VITE_VERCEL_GIT_COMMIT_SHA", sha)
    initSentry(createRouter({ routeTree: createRootRoute() }))
    expect(Sentry.init).toHaveBeenCalledWith(expect.objectContaining({ release }))
  })
})
