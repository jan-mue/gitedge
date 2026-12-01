import {
  Message as PrimitiveMessage,
  MessageContent as PrimitiveMessageContent,
  MessageFooter as PrimitiveMessageFooter,
} from "@/components/ui/message"
import { component } from "./component"

export const Message = component(PrimitiveMessage, {})
export const MessageContent = component(PrimitiveMessageContent, {})
export const MessageFooter = component(PrimitiveMessageFooter, {})
