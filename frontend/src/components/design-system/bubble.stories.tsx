import type { Meta, StoryObj } from "@storybook/react-vite"
import { Bubble, BubbleContent } from "@/components/design-system"

const meta = {
  title: "Components/Bubble",
  component: Bubble,
  args: { children: null },
} satisfies Meta<typeof Bubble>
export default meta
type Story = StoryObj

export const Variants: Story = {
  render: () => (
    <div className="flex flex-wrap gap-3">
      <Bubble>
        <BubbleContent>Primary</BubbleContent>
      </Bubble>
      <Bubble variant="secondary">
        <BubbleContent>Secondary</BubbleContent>
      </Bubble>
      <Bubble variant="muted">
        <BubbleContent>Muted</BubbleContent>
      </Bubble>
      <Bubble variant="outline">
        <BubbleContent>Outline</BubbleContent>
      </Bubble>
    </div>
  ),
}

export const LongText: Story = {
  render: () => (
    <Bubble>
      <BubbleContent>
        {`This is a longer message that wraps across multiple lines.\nThe bubble keeps the original line breaks.`}
      </BubbleContent>
    </Bubble>
  ),
}
