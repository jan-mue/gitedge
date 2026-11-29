import type { Meta, StoryObj } from "@storybook/react-vite"
import { CircleCheck, Terminal } from "lucide-react"
import {
  CommandOutput,
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/design-system"

const meta = {
  title: "Components/Trace",
  component: Trace,
  args: { children: null },
} satisfies Meta<typeof Trace>
export default meta
type Story = StoryObj

export const ReasoningAndCommand: Story = {
  render: () => (
    <Trace>
      <TraceCollapsible>
        <TraceCollapsibleTrigger>
          <TraceLine>
            <TraceIcon>
              <CircleCheck />
            </TraceIcon>
            <TraceTitle>Thought for 14s</TraceTitle>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          I need to find where the theme provider is configured before changing the settings page.
        </TraceCollapsibleContent>
      </TraceCollapsible>
      <TraceCollapsible>
        <TraceCollapsibleTrigger>
          <TraceLine>
            <TraceIcon>
              <Terminal />
            </TraceIcon>
            <TraceTitle>Ran rg -l ThemeProvider app</TraceTitle>
          </TraceLine>
        </TraceCollapsibleTrigger>
        <TraceCollapsibleContent>
          <CommandOutput output={"app/layout.tsx\napp/providers.tsx"} status="success" />
        </TraceCollapsibleContent>
      </TraceCollapsible>
    </Trace>
  ),
}
