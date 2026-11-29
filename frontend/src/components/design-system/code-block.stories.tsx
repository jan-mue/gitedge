import type { Meta, StoryObj } from "@storybook/react-vite"
import { CodeBlock, CodeBlockContent, CodeBlockTitle, CommandOutput } from "@/components/design-system"

const meta = {
  title: "Components/Command Output",
  component: CommandOutput,
  args: { output: "app/layout.tsx\napp/providers.tsx", status: "success" },
} satisfies Meta<typeof CommandOutput>
export default meta
type Story = StoryObj<typeof meta>

export const Success: Story = {}

export const Failure: Story = {
  args: { output: "command not found: rg", status: "error" },
}

export const PlainCodeBlock: Story = {
  render: () => (
    <CodeBlock size="sm">
      <CodeBlockTitle>example.ts</CodeBlockTitle>
      <CodeBlockContent wrap>{"export const answer = 42"}</CodeBlockContent>
    </CodeBlock>
  ),
}
