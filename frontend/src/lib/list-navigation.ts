import type { KeyboardEvent } from "react"

export const focusListOption = (event: KeyboardEvent<Element>, list: HTMLElement | null, fromSearch = false) => {
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return
  // Home/End retain their text-editing behavior in the search input.
  if (fromSearch && (event.key === "Home" || event.key === "End")) return
  const options = Array.from(list?.querySelectorAll<HTMLButtonElement>('[role="option"]:not(:disabled)') ?? [])
  if (!options.length) return
  event.preventDefault()
  const current = options.indexOf(document.activeElement as HTMLButtonElement)
  const index =
    event.key === "Home"
      ? 0
      : event.key === "End"
        ? options.length - 1
        : event.key === "ArrowUp"
          ? current < 0
            ? options.length - 1
            : (current - 1 + options.length) % options.length
          : (current + 1) % options.length
  options[index]?.focus()
}
