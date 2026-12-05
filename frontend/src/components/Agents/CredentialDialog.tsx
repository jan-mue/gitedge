import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { KeyRound, Trash2 } from "lucide-react"
import { useEffect, useMemo } from "react"
import { useForm } from "react-hook-form"
import { z } from "zod"
import {
  agentsCredentialsOptions,
  agentsCredentialsQueryKey,
  agentsModelsQueryKey,
  agentsProvidersOptions,
  agentsRemoveCredentialsMutation,
  agentsSaveCredentialsMutation,
} from "@/client/@tanstack/react-query.gen"
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Label,
  SelectField,
} from "@/components/design-system"
import { extractErrorMessage } from "@/utils"

const credentialSchema = z.object({
  provider: z.string().min(1, "Select a provider"),
  label: z.string().trim().min(1, "Enter a label").max(200),
  secret: z.string().max(100000),
})
type Values = z.infer<typeof credentialSchema>

const emptyValues = (provider = "opencode-zen"): Values => ({
  provider,
  label: "",
  secret: "",
})

export const CredentialDialog = ({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) => {
  const query = useQueryClient()
  const providers = useQuery({ ...agentsProvidersOptions(), enabled: open })
  const connections = useQuery({ ...agentsCredentialsOptions(), enabled: open })
  const form = useForm<Values>({ resolver: zodResolver(credentialSchema), defaultValues: emptyValues() })
  const provider = form.watch("provider")
  const spec = providers.data?.find((value) => value.provider === provider)
  const editableProviders = useMemo(() => (providers.data ?? []).filter((value) => value.editable), [providers.data])
  useEffect(() => {
    if (editableProviders.some((value) => value.provider === form.getValues("provider"))) return
    const first = editableProviders[0]
    form.reset(first ? { provider: first.provider, label: first.label, secret: "" } : emptyValues(""))
  }, [editableProviders, form])
  const save = useMutation({
    ...agentsSaveCredentialsMutation(),
    onSuccess: async () => {
      form.reset(emptyValues(provider))
      await Promise.all([
        query.invalidateQueries({ queryKey: agentsCredentialsQueryKey() }),
        query.invalidateQueries({ queryKey: agentsModelsQueryKey() }),
      ])
    },
  })
  const remove = useMutation({
    ...agentsRemoveCredentialsMutation(),
    onSuccess: () =>
      Promise.all([
        query.invalidateQueries({ queryKey: agentsCredentialsQueryKey() }),
        query.invalidateQueries({ queryKey: agentsModelsQueryKey() }),
      ]),
  })
  const close = (value: boolean) => {
    if (!value) form.reset(emptyValues())
    onOpenChange(value)
  }
  const saveConnection = ({ provider, label, secret }: Values) =>
    save.mutate({
      path: { provider },
      body: { label, secret: secret || null },
    })
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent appearance="access">
        <DialogHeader>
          <DialogTitle>AI credentials</DialogTitle>
          <DialogDescription>
            Configure provider keys. Ollama endpoints are managed by the deployment. Saved credentials are encrypted and
            never returned to the browser.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          {connections.data?.map((connection) => (
            <div
              key={connection.provider}
              className="flex items-center justify-between rounded-lg border border-border p-3"
            >
              <div className="flex items-center gap-3">
                <KeyRound className="size-4 text-muted-foreground" />
                <div>
                  <p className="text-sm font-medium">{connection.label}</p>
                  <p className="text-xs text-muted-foreground">
                    {providers.data?.find((value) => value.provider === connection.provider)?.label ??
                      connection.provider}
                    {connection.base_url ? ` · ${connection.base_url}` : ""}
                  </p>
                </div>
              </div>
              {connection.editable !== false ? (
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={`Remove ${connection.label}`}
                  disabled={remove.isPending}
                  onClick={() => remove.mutate({ path: { provider: connection.provider } })}
                >
                  <Trash2 className="size-4" />
                </Button>
              ) : (
                <span className="text-xs font-medium text-muted-foreground">Managed</span>
              )}
            </div>
          ))}
          {!connections.data?.length && (
            <p className="rounded-lg border border-border p-3 text-sm text-muted-foreground">
              No providers configured. Add one below to load its models.
            </p>
          )}
        </div>
        <form className="space-y-4" onSubmit={form.handleSubmit(saveConnection)}>
          <div className="space-y-2">
            <Label htmlFor="agent-provider">Provider</Label>
            <SelectField
              id="agent-provider"
              value={provider}
              onValueChange={(value) => {
                const next = editableProviders.find((item) => item.provider === value)
                form.reset({
                  provider: value,
                  label: next?.label ?? "",
                  secret: "",
                })
              }}
              options={editableProviders.map((value) => ({ value: value.provider, label: value.label }))}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="agent-credential-label">Connection label</Label>
            <Input
              id="agent-credential-label"
              autoComplete="off"
              {...form.register("label")}
              placeholder="My account"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="agent-provider-secret">{spec?.secret_required ? "API key" : "API key (optional)"}</Label>
            <Input
              id="agent-provider-secret"
              type="password"
              autoComplete="new-password"
              {...form.register("secret")}
            />
          </div>
          {Object.values(form.formState.errors).map((error) => (
            <p key={error.message} role="alert" className="text-sm text-destructive">
              {error.message}
            </p>
          ))}
          {(save.error ?? remove.error ?? providers.error ?? connections.error) && (
            <p role="alert" className="text-sm text-destructive">
              {extractErrorMessage(save.error ?? remove.error ?? providers.error ?? connections.error)}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => close(false)}>
              Close
            </Button>
            <Button type="submit" loading={save.isPending}>
              Save connection
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
