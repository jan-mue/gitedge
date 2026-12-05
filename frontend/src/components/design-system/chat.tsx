import { type ReactNode, useEffect } from "react"
import {
  MessageScroller as PrimitiveMessageScroller,
  MessageScrollerButton as PrimitiveMessageScrollerButton,
  MessageScrollerContent as PrimitiveMessageScrollerContent,
  MessageScrollerItem as PrimitiveMessageScrollerItem,
  MessageScrollerProvider as PrimitiveMessageScrollerProvider,
  MessageScrollerViewport as PrimitiveMessageScrollerViewport,
  useMessageScroller,
} from "@/components/ui/message-scroller"
import { component } from "./component"

const ScrollOnChange = (props: { value: unknown }) => {
  const { scrollToEnd } = useMessageScroller()
  useEffect(() => {
    if (props.value === undefined) return
    scrollToEnd({ behavior: "smooth" })
  }, [scrollToEnd, props.value])
  return null
}

export const ChatScroller = ({ children, scrollOn }: { children: ReactNode; scrollOn?: unknown }) => (
  <div className="flex min-h-0 flex-1 flex-col">
    <PrimitiveMessageScrollerProvider autoScroll>
      <PrimitiveMessageScroller className="flex-1">
        <ScrollOnChange value={scrollOn} />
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
