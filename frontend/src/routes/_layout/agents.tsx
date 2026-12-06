import { createFileRoute } from "@tanstack/react-router"
import { z } from "zod"
import { AgentWorkspace } from "@/components/Agents/AgentWorkspace"
import { notificationOriginSchema } from "@/components/Notifications/search"

export const Route = createFileRoute("/_layout/agents")({
  component: AgentWorkspace,
  validateSearch: z.object({ conversation: z.string().uuid().optional(), ...notificationOriginSchema.shape }),
  head: () => ({ meta: [{ title: "Agents - GitEdge" }] }),
})
