import {
  InputGroup as PrimitiveInputGroup,
  InputGroupAddon as PrimitiveInputGroupAddon,
  InputGroupButton as PrimitiveInputGroupButton,
  InputGroupTextarea as PrimitiveInputGroupTextarea,
} from "@/components/ui/input-group"
import { component } from "./component"

export const InputGroup = component(PrimitiveInputGroup, {
  chat: "rounded-2xl border-border bg-secondary shadow-sm transition-colors focus-within:border-primary/60",
  chatAttached:
    "rounded-2xl rounded-t-xl border-border bg-secondary shadow-sm transition-colors focus-within:border-primary/60",
})
export const InputGroupTextarea = component(PrimitiveInputGroupTextarea, {
  chat: "px-4 pt-3 text-sm text-foreground",
})
export const InputGroupAddon = component(PrimitiveInputGroupAddon, {
  chatFooter: "justify-end gap-1 px-2 pb-2",
})
export const InputGroupButton = component(PrimitiveInputGroupButton, {
  chatSend: "rounded-full",
})
