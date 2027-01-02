import type { ReactNode } from "react"
import {
  MessageScroller as PrimitiveMessageScroller,
  MessageScrollerButton as PrimitiveMessageScrollerButton,
  MessageScrollerContent as PrimitiveMessageScrollerContent,
  MessageScrollerItem as PrimitiveMessageScrollerItem,
  MessageScrollerProvider as PrimitiveMessageScrollerProvider,
  MessageScrollerViewport as PrimitiveMessageScrollerViewport,
} from "@/components/ui/message-scroller"
import { component } from "./component"

export const ChatScroller = ({ children }: { children: ReactNode }) => (
  <div className="flex min-h-0 flex-1 flex-col">
    <PrimitiveMessageScrollerProvider autoScroll>
      <PrimitiveMessageScroller className="flex-1">
        <PrimitiveMessageScrollerViewport>
          <PrimitiveMessageScrollerContent className="mx-auto w-full max-w-3xl gap-6 px-4 py-8">
            {children}
          </PrimitiveMessageScrollerContent>
        </PrimitiveMessageScrollerViewport>
        <PrimitiveMessageScrollerButton />
      </PrimitiveMessageScroller>
    </PrimitiveMessageScrollerProvider>
  </div>
)

export const ChatItem = component(PrimitiveMessageScrollerItem, {})
