import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useNavigate, useSearch } from "@tanstack/react-router"
import {
  Archive,
  Check,
  FileText,
  GitBranch,
  GitPullRequest,
  KeyRound,
  Loader2,
  PanelLeft,
  PanelRight,
  Pin,
  Plus,
  Search,
  Server,
  Settings,
  SquarePen,
  SquareTerminal,
  Trash2,
} from "lucide-react"
import { type ReactNode, useState } from "react"
import {
  agentsCreateSessionMutation,
  agentsDeleteSessionMutation,
  agentsEnvironmentsOptions,
  agentsModelsOptions,
  agentsSessionsOptions,
  agentsSessionsQueryKey,
  agentsSubmitMutation,
  agentsUpdateSessionMutation,
} from "@/client/@tanstack/react-query.gen"
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
  Input,
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/design-system"
import { extractErrorMessage } from "@/utils"
import { AgentComposer, AgentConversation } from "./AgentConversation"
import type { EnvironmentPublic, SessionPublic } from "./api"
import { CredentialDialog } from "./CredentialDialog"
import { EnvironmentDialog } from "./EnvironmentDialog"

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section>
    <h2 className="mb-1 px-2 text-xs font-medium text-muted-foreground">{title}</h2>
    <div className="space-y-0.5">{children}</div>
  </section>
)

const ChatSidebar = ({
  sessions,
  selected,
  filter,
  searchOpen,
  onToggleSearch,
  onFilterChange,
  onSelect,
  onCredentials,
  onNewEnvironment,
}: {
  sessions?: SessionPublic[]
  selected?: SessionPublic
  filter: string
  searchOpen: boolean
  onToggleSearch: () => void
  onFilterChange: (value: string) => void
  onSelect: (session?: string) => void
  onCredentials: () => void
  onNewEnvironment: () => void
}) => {
  const visible = sessions?.filter((chat) => chat.title.toLowerCase().includes(filter.toLowerCase()))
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
          {/* biome-ignore lint/a11y/noAutofocus: opened intentionally by the user */}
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
      <div className="px-2">
        <Button variant="agentChat" onClick={() => onSelect()}>
          <SquarePen className="size-4" />
          New chat
        </Button>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto px-2 py-3">
        {pinned.length > 0 && (
          <Section title="Pinned">
            {pinned.map((chat) => (
              <SessionRow key={chat.id} chat={chat} selected={selected?.id} onSelect={onSelect} />
            ))}
          </Section>
        )}
        <Section title="Recents">
          {recents.length ? (
            recents.map((chat) => <SessionRow key={chat.id} chat={chat} selected={selected?.id} onSelect={onSelect} />)
          ) : (
            <p className="px-2 text-sm text-muted-foreground">No chats</p>
          )}
        </Section>
      </div>
      <div className="space-y-0.5 border-t border-border p-2">
        <Button variant="agentChat" onClick={onCredentials}>
          <KeyRound className="size-4 text-muted-foreground" />
          AI credentials
        </Button>
        <Button variant="agentChat" onClick={onNewEnvironment}>
          <Server className="size-4 text-muted-foreground" />
          New environment
        </Button>
      </div>
    </aside>
  )
}

const SessionRow = ({
  chat,
  selected,
  onSelect,
}: {
  chat: SessionPublic
  selected?: string
  onSelect: (session?: string) => void
}) => (
  <Button variant="agentChat" aria-pressed={selected === chat.id} onClick={() => onSelect(chat.id)}>
    {chat.kind === "setup" && <Server className="size-4 shrink-0 text-muted-foreground" />}
    <span className="min-w-0 flex-1 truncate">{chat.title}</span>
    {chat.active_run && <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" />}
  </Button>
)

const EnvironmentBar = ({
  environments,
  environmentId,
  onEnvironmentChange,
  onNewEnvironment,
  onSetup,
}: {
  environments?: EnvironmentPublic[]
  environmentId: string
  onEnvironmentChange: (value: string) => void
  onNewEnvironment: () => void
  onSetup: () => void
}) => {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState("")
  const selected = environments?.find((environment) => environment.id === environmentId)
  const options = (environments ?? []).filter((environment) =>
    environment.name.toLowerCase().includes(query.toLowerCase()),
  )
  return (
    <div className="mx-3 flex items-center gap-1 rounded-t-xl border border-b-0 border-border bg-background/60 px-2 py-1.5 text-sm">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger appearance="agentEnvironment">
          <Server className="size-4" />
          <span className={selected ? "text-foreground" : "text-muted-foreground"}>
            {selected?.name ?? "Select environment"}
          </span>
        </PopoverTrigger>
        <PopoverContent side="top" align="start" appearance="agentEnvironment">
          <div className="mb-1 flex items-center gap-2 border-b border-border px-2 py-1.5">
            <Search className="size-4 text-muted-foreground" />
            <div className="flex-1">
              <Input
                appearance="trackerSearch"
                aria-label="Search environments"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") event.preventDefault()
                }}
                placeholder="Search environments…"
              />
            </div>
          </div>
          {options.map((environment) => (
            <Button
              key={environment.id}
              variant="agentChat"
              onClick={() => {
                onEnvironmentChange(environment.id)
                setOpen(false)
              }}
            >
              <Server className="size-4 text-muted-foreground" />
              <span className="truncate">{environment.name}</span>
              {!environment.snapshot_id && <span className="text-xs text-muted-foreground">setup required</span>}
              {environment.id === environmentId && <Check className="ml-auto size-4" />}
            </Button>
          ))}
          {!options.length && <p className="px-2 py-1.5 text-sm text-muted-foreground">No environments yet</p>}
          <div className="mt-1 border-t border-border pt-1">
            <Button
              variant="agentChat"
              onClick={() => {
                setOpen(false)
                onNewEnvironment()
              }}
            >
              <Plus className="size-4" />
              Create environment
            </Button>
            {selected && (
              <Button
                variant="agentChat"
                onClick={() => {
                  setOpen(false)
                  onSetup()
                }}
              >
                <Settings className="size-4" />
                Open setup chat
              </Button>
            )}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}

const EmptyWorkspace = ({
  environments,
  environmentId,
  onEnvironmentChange,
  onNewEnvironment,
  onSetup,
  model,
  models,
  onModelChange,
  onSend,
}: {
  environments?: EnvironmentPublic[]
  environmentId: string
  onEnvironmentChange: (value: string) => void
  onNewEnvironment: () => void
  onSetup: () => void
  model: string
  models: string[]
  onModelChange: (value: string) => void
  onSend: (prompt: string) => Promise<unknown>
}) => (
  <>
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-4 pb-6 text-center">
      <div className="flex size-14 items-center justify-center rounded-2xl border border-border bg-secondary">
        <SquareTerminal className="size-7 text-primary" />
      </div>
      <h1 className="text-2xl font-semibold text-foreground md:text-3xl">What should we build?</h1>
    </div>
    <div className="mx-auto w-full max-w-3xl px-4 pb-6">
      <AgentComposer
        model={model}
        models={models}
        onModelChange={onModelChange}
        onSend={onSend}
        pending={false}
        placeholder="Do anything"
        header={
          <EnvironmentBar
            environments={environments}
            environmentId={environmentId}
            onEnvironmentChange={onEnvironmentChange}
            onNewEnvironment={onNewEnvironment}
            onSetup={onSetup}
          />
        }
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

const DetailRow = ({ icon: Icon, children }: { icon: typeof Server; children: ReactNode }) => (
  <div className="flex min-w-0 items-center gap-2.5 py-1 text-sm text-foreground">
    <Icon className="size-4 shrink-0 text-muted-foreground" />
    <span className="truncate">{children}</span>
  </div>
)

const EnvironmentDetails = ({
  environment,
  onEdit,
  onSetup,
}: {
  environment?: EnvironmentPublic
  onEdit: () => void
  onSetup: () => void
}) => (
  <div className="space-y-3 rounded-xl border border-border bg-secondary p-4">
    <div className="flex items-center justify-between text-sm text-muted-foreground">
      {environment?.snapshot_id ? "Environment ready" : "Setup required"}
      {environment && (
        <Button variant="ghost" size="icon-sm" onClick={onEdit} aria-label="Edit environment">
          <Settings className="size-4" />
        </Button>
      )}
    </div>
    {environment ? (
      <>
        <div className="space-y-1">
          <DetailRow icon={Server}>{environment.name}</DetailRow>
          <DetailRow icon={GitBranch}>{environment.repositories?.join(", ") || "No repositories attached"}</DetailRow>
        </div>
        <div className="border-t border-border pt-3">
          <p className="mb-1 text-sm text-muted-foreground">Changes</p>
          <DetailRow icon={FileText}>No changes recorded</DetailRow>
        </div>
        <div className="border-t border-border pt-3">
          <p className="mb-1 text-sm text-muted-foreground">Outputs</p>
          <DetailRow icon={GitPullRequest}>No outputs yet</DetailRow>
        </div>
        <div className="border-t border-border pt-3">
          <p className="mb-1 text-sm text-muted-foreground">Environment</p>
          <DetailRow icon={GitBranch}>{environment.repositories?.join(", ") || "No repositories attached"}</DetailRow>
          <DetailRow icon={Server}>{environment.snapshot_id ? "Prepared image" : "Setup chat required"}</DetailRow>
        </div>
        <div className="flex items-center gap-2 border-t border-border pt-3">
          <Button variant="outline" size="compact" fullWidth onClick={onSetup}>
            Open setup chat
          </Button>
          <Button variant="outline" size="compact" onClick={onEdit}>
            Edit
          </Button>
        </div>
      </>
    ) : (
      <p className="text-sm text-muted-foreground">Choose an environment to view its repositories and setup.</p>
    )}
  </div>
)

export const AgentWorkspace = () => {
  const navigate = useNavigate()
  const search = useSearch({ from: "/_layout/agents" })
  const query = useQueryClient()
  const [environmentId, setEnvironmentId] = useState("")
  const [model, setModel] = useState<string | undefined>(
    () => localStorage.getItem("gitedge:agents:model") ?? undefined,
  )
  const [filter, setFilter] = useState("")
  const [searchOpen, setSearchOpen] = useState(false)
  const [environmentDialog, setEnvironmentDialog] = useState(false)
  const [editing, setEditing] = useState<EnvironmentPublic>()
  const [credentials, setCredentials] = useState(false)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [mobile, setMobile] = useState(false)
  const envs = useQuery(agentsEnvironmentsOptions())
  const sessions = useQuery(agentsSessionsOptions())
  const models = useQuery(agentsModelsOptions())
  const selected = sessions.data?.find((chat) => chat.id === search.session)
  const environment = envs.data?.find((env) => env.id === (selected?.environment_id || environmentId))
  const currentModel = models.data?.length
    ? models.data.includes(model ?? "")
      ? (model as string)
      : models.data[0]
    : (model ?? "")
  const changeModel = (value: string) => {
    setModel(value)
    localStorage.setItem("gitedge:agents:model", value)
  }
  const select = (session?: string) => {
    navigate({ to: "/agents", search: session ? { session } : {} })
    setMobile(false)
  }
  const openNewEnvironment = () => {
    setEditing(undefined)
    setEnvironmentDialog(true)
  }
  const patch = useMutation({
    ...agentsUpdateSessionMutation(),
    onSuccess: () => query.invalidateQueries({ queryKey: agentsSessionsQueryKey() }),
  })
  const remove = useMutation({
    ...agentsDeleteSessionMutation(),
    onSuccess: async (_, variables) => {
      query.setQueryData<SessionPublic[]>(agentsSessionsQueryKey(), (old) =>
        old?.filter((chat) => chat.id !== variables.path.session_id),
      )
      setDeleteOpen(false)
      if (search.session === variables.path.session_id) select()
      await query.invalidateQueries({ queryKey: agentsSessionsQueryKey() })
    },
  })
  const createSession = useMutation({ ...agentsCreateSessionMutation() })
  const submit = useMutation({ ...agentsSubmitMutation() })
  const create = async (prompt: string) => {
    if (!environment) throw new Error("Choose an environment first")
    const chat = await createSession.mutateAsync({
      body: {
        environment_id: environment.id,
        title: prompt.slice(0, 200),
        kind: environment.snapshot_id ? "coding" : "setup",
      },
    })
    query.setQueryData<SessionPublic[]>(agentsSessionsQueryKey(), (old) => [chat, ...(old ?? [])])
    await submit.mutateAsync({
      path: { session_id: chat.id },
      body: { request_id: crypto.randomUUID(), prompt, model: currentModel },
    })
    select(chat.id)
    await query.invalidateQueries({ queryKey: agentsSessionsQueryKey() })
  }
  const setup = useMutation({
    ...agentsCreateSessionMutation(),
    onSuccess: async (chat) => {
      await query.invalidateQueries({ queryKey: agentsSessionsQueryKey() })
      select(chat.id)
    },
  })
  const openSetup = () => {
    if (!environment) return
    setup.mutate({
      body: { environment_id: environment.id, title: `Set up ${environment.name}`, kind: "setup" },
    })
  }
  const sidebar = (
    <ChatSidebar
      sessions={sessions.data}
      selected={selected}
      filter={filter}
      searchOpen={searchOpen}
      onToggleSearch={() => {
        setSearchOpen((open) => !open)
        if (searchOpen) setFilter("")
      }}
      onFilterChange={setFilter}
      onSelect={select}
      onCredentials={() => setCredentials(true)}
      onNewEnvironment={openNewEnvironment}
    />
  )
  return (
    <div className="relative flex h-[calc(100dvh-3rem)] min-h-0 overflow-hidden bg-background">
      <div className="hidden md:block md:w-72 md:shrink-0">{sidebar}</div>
      <main className="flex min-w-0 flex-1 flex-col">
        <div className="absolute left-3 top-3 z-10 md:hidden">
          <Button variant="agentTopbar" size="icon-sm" onClick={() => setMobile(true)} aria-label="Toggle chats">
            <PanelLeft className="size-4" />
          </Button>
        </div>
        <div className="absolute right-3 top-3 z-10 flex items-center gap-1.5">
          {selected && (
            <>
              <Button
                variant="agentTopbar"
                size="icon-sm"
                aria-label={selected.pinned ? "Unpin chat" : "Pin chat"}
                aria-pressed={!!selected.pinned}
                onClick={() => patch.mutate({ path: { session_id: selected.id }, body: { pinned: !selected.pinned } })}
              >
                <Pin className="size-4" />
              </Button>
              <Button
                variant="agentTopbar"
                size="icon-sm"
                aria-label="Archive chat"
                disabled={!!selected.active_run}
                onClick={() => {
                  patch.mutate({ path: { session_id: selected.id }, body: { archived: true } })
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
              <Popover>
                <PopoverTrigger appearance="agentDetails" aria-label="Show details">
                  <PanelRight className="size-4" />
                </PopoverTrigger>
                <PopoverContent align="end" appearance="agentDetails">
                  <EnvironmentDetails
                    environment={environment}
                    onEdit={() => {
                      setEditing(environment)
                      setEnvironmentDialog(true)
                    }}
                    onSetup={openSetup}
                  />
                </PopoverContent>
              </Popover>
            </>
          )}
        </div>
        <WorkspaceError error={envs.error ?? sessions.error ?? patch.error ?? remove.error ?? setup.error} />
        {selected ? (
          <AgentConversation
            key={selected.id}
            session={selected}
            model={currentModel}
            models={models.data ?? []}
            onModelChange={changeModel}
          />
        ) : (
          <EmptyWorkspace
            environments={envs.data}
            environmentId={environmentId}
            onEnvironmentChange={setEnvironmentId}
            onNewEnvironment={openNewEnvironment}
            onSetup={openSetup}
            model={currentModel}
            models={models.data ?? []}
            onModelChange={changeModel}
            onSend={create}
          />
        )}
      </main>
      <EnvironmentDialog
        open={environmentDialog}
        onOpenChange={setEnvironmentDialog}
        environment={editing}
        onSaved={(value) => {
          setEnvironmentId(value.id)
        }}
      />
      <CredentialDialog open={credentials} onOpenChange={setCredentials} />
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
              onClick={() => selected && remove.mutate({ path: { session_id: selected.id } })}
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
    </div>
  )
}
