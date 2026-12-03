export type { ConversationPublic, RunPublic } from "@/client"

export type ReasoningEffort = "none" | "low" | "medium" | "high"

export const agentsBase = `${import.meta.env.VITE_API_URL ?? ""}/api/v1/agents`
export const agentHeaders = () => ({
  Authorization: `Bearer ${localStorage.getItem("access_token") ?? ""}`,
  "Content-Type": "application/json",
})
