import { Check, Terminal, X } from "lucide-react"
import type { ComponentProps } from "react"
import {
  CodeBlock as PrimitiveCodeBlock,
  CodeBlockActions as PrimitiveCodeBlockActions,
  CodeBlockContent as PrimitiveCodeBlockContent,
  CodeBlockCopyButton as PrimitiveCodeBlockCopyButton,
  CodeBlockFooter as PrimitiveCodeBlockFooter,
  CodeBlockHeader as PrimitiveCodeBlockHeader,
  CodeBlockTitle as PrimitiveCodeBlockTitle,
} from "@/components/ui/code-block"
import { cn } from "@/lib/utils"
import { component } from "./component"

export const CodeBlock = component(PrimitiveCodeBlock, {})
export const CodeBlockHeader = component(PrimitiveCodeBlockHeader, {})
export const CodeBlockTitle = component(PrimitiveCodeBlockTitle, {})
export const CodeBlockActions = component(PrimitiveCodeBlockActions, {})
export const CodeBlockCopyButton = component(PrimitiveCodeBlockCopyButton, {})

export const CodeBlockContent = ({
  children,
  ...props
}: Omit<ComponentProps<typeof PrimitiveCodeBlockContent>, "className" | "style">) => (
  <PrimitiveCodeBlockContent {...props} className="max-h-80">
    {children}
  </PrimitiveCodeBlockContent>
)

export const CodeBlockFooter = ({ status }: { status: "success" | "error" }) => (
  <PrimitiveCodeBlockFooter
    className={cn("justify-end gap-1", status === "error" ? "text-destructive" : "text-success")}
  >
    {status === "error" ? <X className="size-3" /> : <Check className="size-3" />}
    {status === "error" ? "Failed" : "Success"}
  </PrimitiveCodeBlockFooter>
)

export const CommandOutput = ({ output, status }: { output: string; status: "success" | "error" }) => (
  <CodeBlock size="sm" variant={status === "error" ? "destructive" : "default"}>
    <CodeBlockHeader>
      <CodeBlockTitle>
        <Terminal />
        Shell
      </CodeBlockTitle>
      <CodeBlockActions>
        <CodeBlockCopyButton value={output || "No output"} />
      </CodeBlockActions>
    </CodeBlockHeader>
    <CodeBlockContent wrap>{output || "No output"}</CodeBlockContent>
    <CodeBlockFooter status={status} />
  </CodeBlock>
)
