import { Bubble as PrimitiveBubble, BubbleContent as PrimitiveBubbleContent } from "@/components/ui/bubble"
import { component } from "./component"

export const Bubble = component(PrimitiveBubble, {})
export const BubbleContent = component(PrimitiveBubbleContent, {}, "whitespace-pre-wrap")
