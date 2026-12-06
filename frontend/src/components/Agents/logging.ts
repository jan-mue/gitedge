import type { Message } from "@ag-ui/client"
import * as Sentry from "@sentry/react"

export const logAgentEvent = (message: string, attributes: Record<string, unknown> = {}) => {
  Sentry.logger.info(message, { feature: "agents", ...attributes })
}

export const messageStats = (messages: readonly Message[]) => {
  const ids = new Set<string>()
  const duplicateIds: string[] = []
  const roles = new Map<string, number>()
  for (const message of messages) {
    if (ids.has(message.id)) duplicateIds.push(message.id)
    else ids.add(message.id)
    roles.set(message.role, (roles.get(message.role) ?? 0) + 1)
  }
  return {
    message_count: messages.length,
    duplicate_message_count: duplicateIds.length,
    duplicate_message_ids: duplicateIds.slice(0, 5).join(","),
    user_message_count: roles.get("user") ?? 0,
    assistant_message_count: roles.get("assistant") ?? 0,
    reasoning_message_count: roles.get("reasoning") ?? 0,
    activity_message_count: roles.get("activity") ?? 0,
    tool_message_count: roles.get("tool") ?? 0,
  }
}
