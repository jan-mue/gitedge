import {
  Trace as PrimitiveTrace,
  TraceCollapsible as PrimitiveTraceCollapsible,
  TraceCollapsibleContent as PrimitiveTraceCollapsibleContent,
  TraceCollapsibleTrigger as PrimitiveTraceCollapsibleTrigger,
  TraceIcon as PrimitiveTraceIcon,
  TraceLine as PrimitiveTraceLine,
  TraceTitle as PrimitiveTraceTitle,
} from "@/components/ui/trace"
import { component } from "./component"

export const Trace = component(PrimitiveTrace, {})
export const TraceLine = component(PrimitiveTraceLine, {})
export const TraceIcon = component(PrimitiveTraceIcon, {})
export const TraceTitle = component(PrimitiveTraceTitle, {})
export const TraceCollapsible = component(PrimitiveTraceCollapsible, {})
export const TraceCollapsibleTrigger = component(PrimitiveTraceCollapsibleTrigger, {})
export const TraceCollapsibleContent = component(PrimitiveTraceCollapsibleContent, {}, "whitespace-pre-wrap")
