import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useNavigate, useSearch } from "@tanstack/react-router"
import {
  Archive,
  ChevronDown,
  KeyRound,
  Loader2,
  MessageSquare,
  PanelLeft,
  Pin,
  Plus,
  Search,
  Server,
  Settings,
  SquarePen,
  SquareTerminal,
  Trash2,
} from "lucide-react"
import { type ReactNode, useCallback, useState } from "react"
import type { EnvironmentPublic } from "@/client"
import {
  agentsConversationsOptions,
  agentsConversationsQueryKey,
  agentsCreateConversationMutation,
  agentsDeleteConversationMutation,
  agentsEnvironmentsOptions,
  agentsModelsOptions,
  agentsSubmitMutation,
  agentsUpdateConversationMutation,
} from "@/client/@tanstack/react-query.gen"
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
  Input,
} from "@/components/design-system"
import { NotificationReturnBanner } from "@/components/Notifications/NotificationReturnBanner"
import { extractErrorMessage } from "@/utils"
import { AgentComposer, AgentConversation } from "./AgentConversation"
import type { ConversationPublic, ReasoningEffort } from "./api"
import { CredentialDialog } from "./CredentialDialog"
import { EnvironmentDialog } from "./EnvironmentDialog"

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section>
    <h2 className="mb-1 px-2 text-xs font-medium text-muted-foreground">{title}</h2>
    <div className="space-y-0.5">{children}</div>
  </section>
)

const ConversationRow = ({
  chat,
  selected,
  onSelect,
}: {
  chat: ConversationPublic
  selected?: string
  onSelect: (conversation?: string) => void
}) => (
  <Button variant="agentChat" aria-pressed={selected === chat.id} onClick={() => onSelect(chat.id)}>
    <MessageSquare className="size-4 shrink-0 text-muted-foreground" />
    <span className="min-w-0 flex-1 truncate">{chat.title}</span>
    {chat.active_run && <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" />}
  </Button>
)

const ChatSidebar = ({
  conversations,
  selected,
  filter,
  searchOpen,
  onToggleSearch,
  onFilterChange,
  onSelect,
  onCredentials,
  onNewEnvironment,
}: {
  conversations?: ConversationPublic[]
  selected?: ConversationPublic
  filter: string
  searchOpen: boolean
  onToggleSearch: () => void
  onFilterChange: (value: string) => void
  onSelect: (conversation?: string) => void
  onCredentials: () => void
  onNewEnvironment: () => void
}) => {
  const visible = conversations?.filter((chat) => chat.title.toLowerCase().includes(filter.toLowerCase()))
  const pinned = visible?.filter((chat) => chat.pinned) ?? []
  const recents = visible?.filter((chat) => !chat.pinned) ?? []
  return (
    <aside className="flex h-full min-h-0 w-full flex-col border-r border-border bg-secondary md:w-72 md:shrink-0">
      <div className="flex h-12 items-center justify-between px-4">
        <span className="font-semibold text-foreground">Agents</span>
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onToggleSearch}
          aria-label="Search chats"
          aria-pressed={searchOpen}
        >
          <Search className="size-4" />
        </Button>
      </div>
      {searchOpen && (
        <div className="px-3 pb-2">
          <Input
            autoFocus
            appearance="trackerSearch"
            aria-label="Search chats"
            value={filter}
            onChange={(event) => onFilterChange(event.target.value)}
            placeholder="Search chats…"
          />
        </div>
      )}
      <div className="space-y-0.5 px-2">
        <Button variant="agentChat" onClick={() => onSelect()}>
          <SquarePen className="size-4" />
          New chat
        </Button>
        <Button variant="agentChat" onClick={onNewEnvironment}>
          <Server className="size-4" />
          New environment
        </Button>
        <Button variant="agentChat" onClick={onCredentials}>
          <KeyRound className="size-4" />
          AI credentials
        </Button>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto px-2 py-3">
        {pinned.length > 0 && (
          <Section title="Pinned">
            {pinned.map((chat) => (
              <ConversationRow key={chat.id} chat={chat} selected={selected?.id} onSelect={onSelect} />
            ))}
          </Section>
        )}
        <Section title="Recents">
          {recents.length ? (
            recents.map((chat) => (
              <ConversationRow key={chat.id} chat={chat} selected={selected?.id} onSelect={onSelect} />
            ))
          ) : (
            <p className="px-2 text-sm text-muted-foreground">No chats</p>
          )}
        </Section>
      </div>
    </aside>
  )
}

const EmptyWorkspace = ({
  model,
  models,
  reasoningEffort,
  environments,
  selectedEnvironment,
  onModelChange,
  onReasoningEffortChange,
  onSelectEnvironment,
  onCreateEnvironment,
  onEditEnvironment,
  onSend,
}: {
  model: string
  models: string[]
  reasoningEffort: ReasoningEffort
  environments: EnvironmentPublic[]
  selectedEnvironment?: EnvironmentPublic
  onModelChange: (value: string) => void
  onReasoningEffortChange: (value: ReasoningEffort) => void
  onSelectEnvironment: () => void
  onCreateEnvironment: () => void
  onEditEnvironment: () => void
  onSend: (prompt: string) => Promise<boolean>
}) => (
  <>
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-4 pb-6 text-center">
      <div className="flex size-14 items-center justify-center rounded-2xl border border-border bg-secondary">
        <SquareTerminal className="size-7 text-primary" />
      </div>
      <h1 className="text-2xl font-semibold text-foreground md:text-3xl">What should we build?</h1>
      <p className="max-w-md text-sm text-muted-foreground">
        Choose a prepared environment or set up your repositories for cloud coding.
      </p>
      <div className="flex flex-wrap items-center justify-center gap-2">
        <Button variant="outline" size="compact" onClick={onSelectEnvironment}>
          <Server className="size-4" />
          {selectedEnvironment?.name ?? "Select environment"}
          <ChevronDown className="size-4" />
        </Button>
        <Button variant="ghost" size="compact" onClick={onCreateEnvironment}>
          <Plus className="size-4" />
          New environment
        </Button>
        {selectedEnvironment && (
          <Button variant="ghost" size="icon-sm" aria-label="Edit environment" onClick={onEditEnvironment}>
            <Settings className="size-4" />
          </Button>
        )}
      </div>
      {selectedEnvironment && (
        <p className="text-xs text-muted-foreground">
          {(selectedEnvironment.repositories ?? []).join(", ")} ·{" "}
          {selectedEnvironment.snapshot_id ? "Ready" : "Setup required before coding"}
        </p>
      )}
      {!environments.length && (
        <p className="text-sm text-muted-foreground">Create an environment to connect repositories.</p>
      )}
    </div>
    <div className="mx-auto w-full max-w-3xl px-4 pb-6">
      <AgentComposer
        model={model}
        models={models}
        reasoningEffort={reasoningEffort}
        onModelChange={onModelChange}
        onReasoningEffortChange={onReasoningEffortChange}
        onSend={onSend}
        pending={false}
        placeholder={selectedEnvironment ? "Work with the coding agent" : "Select an environment to start"}
      />
    </div>
  </>
)

const WorkspaceError = ({ error }: { error?: unknown }) => {
  if (!error) return null
  return (
    <p role="alert" className="p-4 text-sm text-destructive">
      {extractErrorMessage(error)}
    </p>
  )
}

export const AgentWorkspace = () => {
  const navigate = useNavigate()
  const search = useSearch({ from: "/_layout/agents" })
  const query = useQueryClient()
  const [model, setModel] = useState<string | undefined>(
    () => localStorage.getItem("gitedge:agents:model") ?? undefined,
  )
  const [reasoningEffort, setReasoningEffort] = useState<ReasoningEffort>(() => {
    const stored = localStorage.getItem("gitedge:agents:reasoning")
    return stored === "none" || stored === "low" || stored === "medium" || stored === "high" ? stored : "high"
  })
  const [filter, setFilter] = useState("")
  const [searchOpen, setSearchOpen] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [credentialsOpen, setCredentialsOpen] = useState(false)
  const [environmentDialogOpen, setEnvironmentDialogOpen] = useState(false)
  const [environmentPickerOpen, setEnvironmentPickerOpen] = useState(false)
  const [editingEnvironment, setEditingEnvironment] = useState<EnvironmentPublic>()
  const [selectedEnvironmentId, setSelectedEnvironmentId] = useState<string | undefined>(
    () => localStorage.getItem("gitedge:agents:environment") ?? undefined,
  )
  const [mobile, setMobile] = useState(false)
  const conversations = useQuery(agentsConversationsOptions())
  const models = useQuery(agentsModelsOptions())
  const environments = useQuery(agentsEnvironmentsOptions())
  const notificationBanner = search.from === "notifications"
  const selected = conversations.data?.find((chat) => chat.id === search.conversation)
  const currentModel = model && models.data?.includes(model) ? model : (models.data?.[0] ?? "")
  const changeModel = useCallback((value: string) => {
    setModel(value)
    localStorage.setItem("gitedge:agents:model", value)
  }, [])
  const changeReasoningEffort = useCallback((value: ReasoningEffort) => {
    setReasoningEffort(value)
    localStorage.setItem("gitedge:agents:reasoning", value)
  }, [])
  const select = (conversation?: string) => {
    navigate({ to: "/agents", search: conversation ? { conversation } : {} })
    setMobile(false)
  }
  const patch = useMutation({
    ...agentsUpdateConversationMutation(),
    onSuccess: () => query.invalidateQueries({ queryKey: agentsConversationsQueryKey() }),
  })
  const remove = useMutation({
    ...agentsDeleteConversationMutation(),
    onSuccess: async (_, variables) => {
      query.setQueryData<ConversationPublic[]>(agentsConversationsQueryKey(), (old) =>
        old?.filter((chat) => chat.id !== variables.path.conversation_id),
      )
      setDeleteOpen(false)
      if (search.conversation === variables.path.conversation_id) select()
      await query.invalidateQueries({ queryKey: agentsConversationsQueryKey() })
    },
  })
  const createConversation = useMutation({ ...agentsCreateConversationMutation() })
  const submit = useMutation({ ...agentsSubmitMutation() })
  const selectedEnvironment =
    environments.data?.find((environment) => environment.id === selectedEnvironmentId) ?? environments.data?.[0]
  const chooseEnvironment = (environmentId: string) => {
    setSelectedEnvironmentId(environmentId)
    localStorage.setItem("gitedge:agents:environment", environmentId)
    setEnvironmentPickerOpen(false)
  }
  const openEnvironmentPicker = () => {
    void environments.refetch()
    setEnvironmentPickerOpen(true)
  }
  const startConversation = async (environment: EnvironmentPublic, kind: "setup" | "coding", prompt: string) => {
    const title = (kind === "setup" ? `Set up ${environment.name}` : prompt).slice(0, 200)
    const chat = await createConversation.mutateAsync({
      body: { title, environment_id: environment.id, kind },
    })
    query.setQueryData<ConversationPublic[]>(agentsConversationsQueryKey(), (old) => [chat, ...(old ?? [])])
    try {
      await submit.mutateAsync({
        path: { conversation_id: chat.id },
        body: {
          request_id: crypto.randomUUID(),
          prompt,
          model: currentModel,
          reasoning_effort: reasoningEffort,
        },
      })
    } finally {
      await query.invalidateQueries({ queryKey: agentsConversationsQueryKey() })
    }
    select(chat.id)
  }
  const create = async (prompt: string): Promise<boolean> => {
    if (!selectedEnvironment) {
      openEnvironmentPicker()
      return false
    }
    if (!selectedEnvironment.snapshot_id) {
      await startConversation(
        selectedEnvironment,
        "setup",
        `Set up this environment for coding. Install dependencies, run the setup script, and save reproducible setup instructions in .gitedge/agents. The user asked: ${prompt}`,
      )
    } else {
      await startConversation(selectedEnvironment, "coding", prompt)
    }
    return true
  }
  const sidebar = (
    <ChatSidebar
      conversations={conversations.data}
      selected={selected}
      filter={filter}
      searchOpen={searchOpen}
      onToggleSearch={() => {
        setSearchOpen((open) => !open)
        if (searchOpen) setFilter("")
      }}
      onFilterChange={setFilter}
      onSelect={select}
      onCredentials={() => setCredentialsOpen(true)}
      onNewEnvironment={() => {
        setEditingEnvironment(undefined)
        setEnvironmentDialogOpen(true)
      }}
    />
  )
  return (
    <div className="relative flex h-[calc(100dvh-3rem-1px)] min-h-0 overflow-hidden bg-background">
      <div className="hidden md:block md:w-72 md:shrink-0">{sidebar}</div>
      <main className="flex min-w-0 flex-1 flex-col">
        <NotificationReturnBanner />
        <div className={`absolute left-3 z-10 md:hidden ${notificationBanner ? "top-20" : "top-3"}`}>
          <Button variant="agentTopbar" size="icon-sm" onClick={() => setMobile(true)} aria-label="Toggle chats">
            <PanelLeft className="size-4" />
          </Button>
        </div>
        <div
          className={`absolute right-3 z-10 flex items-center gap-1.5 ${notificationBanner ? "top-20 md:top-14" : "top-3"}`}
        >
          {selected && (
            <>
              <Button
                variant="agentTopbar"
                size="icon-sm"
                aria-label={selected.pinned ? "Unpin chat" : "Pin chat"}
                aria-pressed={!!selected.pinned}
                onClick={() =>
                  patch.mutate({
                    path: { conversation_id: selected.id },
                    body: { pinned: !selected.pinned },
                  })
                }
              >
                <Pin className="size-4" />
              </Button>
              <Button
                variant="agentTopbar"
                size="icon-sm"
                aria-label="Archive chat"
                disabled={!!selected.active_run}
                onClick={() => {
                  patch.mutate({ path: { conversation_id: selected.id }, body: { archived: true } })
                  select()
                }}
              >
                <Archive className="size-4" />
              </Button>
              <Button
                variant="agentTopbar"
                size="icon-sm"
                aria-label="Delete chat"
                disabled={!!selected.active_run}
                onClick={() => setDeleteOpen(true)}
              >
                <Trash2 className="size-4" />
              </Button>
            </>
          )}
        </div>
        <WorkspaceError
          error={
            conversations.error ??
            models.error ??
            environments.error ??
            patch.error ??
            remove.error ??
            createConversation.error ??
            submit.error
          }
        />
        {selected ? (
          <AgentConversation
            key={selected.id}
            conversationId={selected.id}
            model={currentModel}
            models={models.data ?? []}
            reasoningEffort={reasoningEffort}
            onModelChange={changeModel}
            onReasoningEffortChange={changeReasoningEffort}
          />
        ) : (
          <EmptyWorkspace
            model={currentModel}
            models={models.data ?? []}
            reasoningEffort={reasoningEffort}
            environments={environments.data ?? []}
            selectedEnvironment={selectedEnvironment}
            onModelChange={changeModel}
            onReasoningEffortChange={changeReasoningEffort}
            onSelectEnvironment={openEnvironmentPicker}
            onCreateEnvironment={() => {
              setEditingEnvironment(undefined)
              setEnvironmentDialogOpen(true)
            }}
            onEditEnvironment={() => {
              if (!selectedEnvironment) return
              setEditingEnvironment(selectedEnvironment)
              setEnvironmentDialogOpen(true)
            }}
            onSend={create}
          />
        )}
        {!models.isPending && !models.error && !models.data?.length && (
          <p className="p-4 text-sm text-muted-foreground">
            No models are available. Configure a provider in AI credentials.
          </p>
        )}
      </main>
      <Dialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <DialogContent appearance="compact">
          <DialogTitle>Delete chat?</DialogTitle>
          <DialogDescription>
            This permanently deletes “{selected?.title}” and its conversation history.
          </DialogDescription>
          <DialogFooter>
            <Button variant="outline" size="compact" onClick={() => setDeleteOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              size="compact"
              loading={remove.isPending}
              onClick={() => selected && remove.mutate({ path: { conversation_id: selected.id } })}
            >
              Delete chat
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={mobile} onOpenChange={setMobile}>
        <DialogContent appearance="compact">
          <DialogTitle>Chats</DialogTitle>
          <div className="h-[70dvh]">{sidebar}</div>
        </DialogContent>
      </Dialog>
      <Dialog open={environmentPickerOpen} onOpenChange={setEnvironmentPickerOpen}>
        <DialogContent appearance="compact">
          <DialogTitle>Select an environment</DialogTitle>
          <DialogDescription>Agents run inside a prepared cloud environment.</DialogDescription>
          <div className="mt-3 max-h-[50dvh] space-y-1 overflow-y-auto">
            {environments.data?.length ? (
              environments.data.map((environment) => (
                <Button
                  key={environment.id}
                  variant="agentChat"
                  aria-pressed={environment.id === selectedEnvironment?.id}
                  onClick={() => chooseEnvironment(environment.id)}
                >
                  <Server className="size-4 shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1 truncate text-left">{environment.name}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {environment.snapshot_id ? "Ready" : "Setup required"}
                  </span>
                </Button>
              ))
            ) : (
              <p className="px-2 py-3 text-sm text-muted-foreground">No environments yet.</p>
            )}
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              size="compact"
              onClick={() => {
                setEnvironmentPickerOpen(false)
                setEditingEnvironment(undefined)
                setEnvironmentDialogOpen(true)
              }}
            >
              <Plus className="size-4" />
              New environment
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <EnvironmentDialog
        open={environmentDialogOpen}
        onOpenChange={setEnvironmentDialogOpen}
        environment={editingEnvironment}
        onCreated={(environment) => {
          chooseEnvironment(environment.id)
          if (!currentModel) return
          void startConversation(
            environment,
            "setup",
            "Set up this environment for coding. Install dependencies, run the setup script, and save reproducible setup instructions in .gitedge/agents.",
          ).catch(() => {
            // WorkspaceError displays the failed mutation.
          })
        }}
      />
      <CredentialDialog open={credentialsOpen} onOpenChange={setCredentialsOpen} />
    </div>
  )
}
