import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { GitBranch, Loader2, Search, Server } from "lucide-react"
import { useEffect, useState } from "react"
import type { EnvironmentCreate, EnvironmentPublic } from "@/client"
import {
  agentsCreateEnvironmentMutation,
  agentsEnvironmentsQueryKey,
  agentsUpdateEnvironmentMutation,
  repositoriesListRepositoriesOptions,
} from "@/client/@tanstack/react-query.gen"
import {
  Button,
  Checkbox,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
  Input,
  Textarea,
} from "@/components/design-system"
import { extractErrorMessage } from "@/utils"

type Props = {
  open: boolean
  onOpenChange: (open: boolean) => void
  environment?: EnvironmentPublic
  onCreated?: (environment: EnvironmentPublic) => void
}

const emptyForm: EnvironmentCreate = {
  name: "",
  repositories: [],
  setup_script: "",
  instructions: "",
}

export const EnvironmentDialog = ({ open, onOpenChange, environment, onCreated }: Props) => {
  const query = useQueryClient()
  const repositories = useQuery({ ...repositoriesListRepositoriesOptions(), enabled: open && !environment })
  const [form, setForm] = useState<EnvironmentCreate>(emptyForm)
  const [search, setSearch] = useState("")
  const create = useMutation({
    ...agentsCreateEnvironmentMutation(),
    onSuccess: async (created) => {
      await query.invalidateQueries({ queryKey: agentsEnvironmentsQueryKey() })
      onCreated?.(created)
      onOpenChange(false)
    },
  })
  const update = useMutation({
    ...agentsUpdateEnvironmentMutation(),
    onSuccess: async () => {
      await query.invalidateQueries({ queryKey: agentsEnvironmentsQueryKey() })
      onOpenChange(false)
    },
  })
  const editing = !!environment
  const pending = create.isPending || update.isPending
  const error = editing ? update.error : (create.error ?? repositories.error)

  useEffect(() => {
    if (!open) return
    setSearch("")
    setForm(
      environment
        ? {
            name: environment.name,
            repositories: environment.repositories ?? [],
            setup_script: environment.setup_script,
            instructions: environment.instructions,
          }
        : emptyForm,
    )
  }, [open, environment])

  const set = <K extends keyof EnvironmentCreate>(key: K, value: EnvironmentCreate[K]) =>
    setForm((current) => ({ ...current, [key]: value }))
  const toggle = (repository: string) =>
    set(
      "repositories",
      form.repositories.includes(repository)
        ? form.repositories.filter((item) => item !== repository)
        : [...form.repositories, repository],
    )
  const filtered = (repositories.data?.data ?? []).filter((repository) =>
    `${repository.owner}/${repository.name}`.toLowerCase().includes(search.toLowerCase()),
  )
  const canSave = !!form.name.trim() && form.repositories.length > 0 && !pending

  const submit = () => {
    if (!canSave) return
    if (environment) {
      update.mutate({
        path: { environment_id: environment.id },
        body: {
          name: form.name,
          setup_script: form.setup_script,
          instructions: form.instructions,
        },
      })
      return
    }
    create.mutate({ body: form })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent appearance="compact">
        <div className="space-y-2 text-center">
          <div className="mx-auto flex size-16 items-center justify-center rounded-2xl border border-primary/30 bg-primary/15">
            <Server className="size-8 text-primary" />
          </div>
          <DialogTitle>{editing ? form.name || "Environment" : "Create an environment"}</DialogTitle>
          <DialogDescription>
            {editing
              ? "Repository membership is fixed. Create a new environment to use different repositories."
              : "Select repositories so the agent can work out what to install and how to configure your environment."}
          </DialogDescription>
          <p className="flex items-center justify-center gap-1.5 text-sm text-muted-foreground">
            <GitBranch className="size-4" />
            Connected to GitEdge
          </p>
        </div>

        <div className="mt-4 space-y-2">
          <p className="text-sm font-medium text-foreground">Environment name</p>
          <Input
            aria-label="Environment name"
            maxLength={200}
            value={form.name}
            onChange={(event) => set("name", event.target.value)}
            placeholder="My coding environment"
          />
        </div>

        <div className="mt-4 space-y-2">
          {editing ? (
            <p className="text-sm text-muted-foreground">{form.repositories.join(", ")}</p>
          ) : (
            <>
              <p className="text-sm font-medium text-foreground">Select repositories</p>
              <div className="relative">
                <Search className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  aria-label="Search repositories"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  placeholder="Search"
                />
              </div>
              <div className="max-h-56 overflow-y-auto border-b border-border">
                {repositories.isPending ? (
                  <div className="flex items-center gap-2 px-2 py-3 text-sm text-muted-foreground">
                    <Loader2 className="size-4 animate-spin" /> Loading repositories…
                  </div>
                ) : filtered.length ? (
                  filtered.map((repository) => {
                    const name = `${repository.owner}/${repository.name}`
                    return (
                      <div key={name} className="flex items-center gap-3 rounded-md px-2 py-2 text-sm hover:bg-accent">
                        <Checkbox
                          id={`repository-${name}`}
                          checked={form.repositories.includes(name)}
                          onCheckedChange={() => toggle(name)}
                        />
                        <label htmlFor={`repository-${name}`} className="cursor-pointer">
                          <span className="text-muted-foreground">{repository.owner}/</span>
                          <span className="text-foreground">{repository.name}</span>
                        </label>
                      </div>
                    )
                  })
                ) : (
                  <p className="px-2 py-3 text-sm text-muted-foreground">No repositories found</p>
                )}
              </div>
            </>
          )}
        </div>

        <div className="mt-4 space-y-2">
          <p className="text-sm font-medium text-foreground">Setup script</p>
          <Textarea
            aria-label="Setup script"
            rows={4}
            value={form.setup_script}
            onChange={(event) => set("setup_script", event.target.value)}
            placeholder="bun install --frozen-lockfile"
          />
        </div>

        <div className="mt-4 space-y-2">
          <p className="text-sm font-medium text-foreground">Instructions</p>
          <Textarea
            aria-label="Environment instructions"
            rows={3}
            value={form.instructions}
            onChange={(event) => set("instructions", event.target.value)}
            placeholder="Tell the coding agent how this repository should be used."
          />
        </div>

        {error && (
          <p role="alert" className="mt-3 text-sm text-destructive">
            {extractErrorMessage(error)}
          </p>
        )}

        <DialogFooter>
          <div className="flex w-full items-center justify-between">
            <span className="text-sm text-muted-foreground">
              {form.repositories.length ? `${form.repositories.length} selected` : "None selected"}
            </span>
            <div className="flex gap-2">
              <Button variant="outline" size="compact" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button variant="default" size="compact" disabled={!canSave} loading={pending} onClick={submit}>
                {editing ? "Save" : "Get started"}
              </Button>
            </div>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
