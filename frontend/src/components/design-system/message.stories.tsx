import type { Meta, StoryObj } from "@storybook/react-vite"
import { Bubble, BubbleContent, Message, MessageContent, MessageFooter } from "@/components/design-system"

const meta = {
  title: "Components/Message",
  component: Message,
  args: { align: "start", children: null },
} satisfies Meta<typeof Message>
export default meta
type Story = StoryObj

export const Conversation: Story = {
  render: () => (
    <div className="flex max-w-2xl flex-col gap-6">
      <Message align="end">
        <MessageContent>
          <Bubble>
            <BubbleContent>Add a dark mode toggle to the settings page.</BubbleContent>
          </Bubble>
        </MessageContent>
      </Message>
      <Message align="start">
        <MessageContent>
          <p className="text-sm text-foreground">I found the theme provider and added a toggle to the settings page.</p>
        </MessageContent>
        <MessageFooter>Just now</MessageFooter>
      </Message>
    </div>
  ),
}
