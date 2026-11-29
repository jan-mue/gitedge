import type { Meta, StoryObj } from "@storybook/react-vite"
import { ArrowUp } from "lucide-react"
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupTextarea } from "@/components/design-system"

const meta = {
  title: "Components/Chat Composer",
  component: InputGroup,
  args: { appearance: "chat", children: null },
} satisfies Meta<typeof InputGroup>
export default meta
type Story = StoryObj

export const Composer: Story = {
  render: () => (
    <InputGroup appearance="chat">
      <InputGroupTextarea appearance="chat" rows={2} placeholder="Work with the agent" />
      <InputGroupAddon align="block-end" appearance="chatFooter">
        <InputGroupButton size="sm" variant="ghost">
          Qwen2.5 0.5b
        </InputGroupButton>
        <InputGroupButton size="icon-sm" variant="default" appearance="chatSend" aria-label="Send message">
          <ArrowUp />
        </InputGroupButton>
      </InputGroupAddon>
    </InputGroup>
  ),
}
