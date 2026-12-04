import type { Meta, StoryObj } from "@storybook/react-vite"
import { Bubble, BubbleContent, ChatItem, ChatScroller, Message, MessageContent } from "@/components/design-system"

const meta = {
  title: "Components/Chat",
  component: ChatScroller,
  args: { children: null },
} satisfies Meta<typeof ChatScroller>
export default meta
type Story = StoryObj

export const Conversation: Story = {
  render: () => (
    <div className="flex h-96 flex-col rounded-lg border border-border p-4">
      <ChatScroller>
        <ChatItem messageId="1" scrollAnchor>
          <Message align="end">
            <MessageContent>
              <Bubble>
                <BubbleContent>Add a dark mode toggle to the settings page.</BubbleContent>
              </Bubble>
            </MessageContent>
          </Message>
        </ChatItem>
        <ChatItem messageId="2">
          <Message align="start">
            <MessageContent>
              <p className="text-sm text-foreground">
                next-themes is already set up, so I added a toggle to the settings page.
              </p>
            </MessageContent>
          </Message>
        </ChatItem>
      </ChatScroller>
    </div>
  ),
}
