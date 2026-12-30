import { act, renderHook, screen } from "@testing-library/react"
import { describe, expect, test } from "vitest"
import { render } from "@/test/test-utils"
import { useDialogForm } from "./useDialogForm"

const Form = () => {
  const { form } = useDialogForm({ defaultValues: { name: "" } })
  const { errors } = form.formState

  return (
    <div>
      <input
        aria-label="Name"
        {...form.register("name", {
          minLength: { value: 3, message: "Too short" },
          pattern: { value: /^[0-9]+$/, message: "Digits only" },
        })}
      />
      {Object.values(errors.name?.types ?? {}).map((message) => (
        <p key={String(message)}>{String(message)}</p>
      ))}
    </div>
  )
}

describe("useDialogForm", () => {
  test("validates on blur and exposes every validation error", async () => {
    const { user } = render(<Form />)
    await user.type(screen.getByRole("textbox", { name: "Name" }), "a")
    expect(screen.queryByText("Too short")).not.toBeInTheDocument()
    expect(screen.queryByText("Digits only")).not.toBeInTheDocument()

    await user.tab()
    expect(await screen.findByText("Too short")).toBeInTheDocument()
    expect(screen.getByText("Digits only")).toBeInTheDocument()
  })

  test("opens and closes independently of form values and restores defaults on reset", () => {
    const { result } = renderHook(() => useDialogForm({ defaultValues: { name: "" } }))

    expect(result.current.isOpen).toBe(false)
    expect(result.current.form.getValues("name")).toBe("")

    act(() => result.current.setIsOpen(true))
    act(() => result.current.form.setValue("name", "example"))

    expect(result.current.isOpen).toBe(true)
    expect(result.current.form.getValues("name")).toBe("example")

    act(() => result.current.form.reset())
    act(() => result.current.setIsOpen(false))

    expect(result.current.isOpen).toBe(false)
    expect(result.current.form.getValues("name")).toBe("")
  })
})
