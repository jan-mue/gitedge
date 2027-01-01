import type { BunOptions } from "@sentry/bun"
import * as Sentry from "@sentry/bun"

type Component = "actions-compiler" | "actions-runner"
type TelemetryOptions = Pick<BunOptions, "dsn" | "environment" | "release" | "transport"> & { sampleRate?: string }

export function initTelemetry(component: Component, { sampleRate, ...options }: TelemetryOptions): void {
  if (!options.dsn || options.environment === "development") return
  const rate = Number(sampleRate?.trim() || "1")
  if (!Number.isFinite(rate) || rate < 0 || rate > 1) throw new RangeError("Sentry sample rate must be between 0 and 1")
  // Only explicit spans and sanitized errors may leave this process.
  Sentry.initWithoutDefaultIntegrations({
    ...options,
    serverName: component,
    initialScope: { tags: { component } },
    tracesSampleRate: rate,
    enableRuntimeChannelInjection: false,
    tracePropagationTargets: [],
    dataCollection: {
      userInfo: false,
      cookies: false,
      httpHeaders: false,
      httpBodies: [],
      urlQueryParams: false,
      stackFrameVariables: false,
      frameContextLines: 0,
    },
    maxBreadcrumbs: 0,
    beforeSend(event) {
      for (const exception of event.exception?.values ?? []) {
        exception.type = "Error"
        exception.value = String(event.tags?.operation ?? "Actions internal failure")
        delete exception.mechanism?.data
      }
      delete event.message
      delete event.request
      delete event.user
      delete event.extra
      return event
    },
  })
}

export function captureInternalError(error: unknown, operation: string): void {
  Sentry.captureException(error instanceof Error ? error : new Error(operation), { tags: { operation } })
}
