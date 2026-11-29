import * as Primitive from "@radix-ui/react-popover"
import type { ComponentProps } from "react"
import { component } from "./component"

export const Popover = component(Primitive.Root, {})
export const PopoverTrigger = component(Primitive.Trigger, {
  agentEnvironment: "flex items-center gap-1.5 rounded-md px-2 py-0.5 hover:bg-accent",
  agentDetails:
    "flex items-center gap-1.5 rounded-md border border-border bg-secondary px-2 py-1.5 text-xs text-foreground hover:bg-accent data-[state=open]:bg-accent",
})
export const PopoverClose = component(Primitive.Close, {})
const Content = component(
  Primitive.Content,
  {
    default: "p-3",
    review: "w-[38rem] p-4",
    starLists: "w-56 p-0",
    watchSettings: "w-64 p-0",
    agentEnvironment: "w-72 p-1",
    agentDetails: "w-80 border-0 bg-transparent p-0 shadow-lg",
  },
  "z-50 max-w-[calc(100vw-2rem)] max-h-[min(80vh,var(--radix-popover-content-available-height))] overflow-y-auto rounded-lg border border-border bg-popover text-popover-foreground shadow-xl outline-none data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:slide-in-from-top-1 motion-reduce:animate-none",
)
export const PopoverContent = (props: ComponentProps<typeof Content>) => (
  <Primitive.Portal>
    <Content appearance="default" align="end" sideOffset={8} collisionPadding={16} {...props} />
  </Primitive.Portal>
)
