import { useState } from "react"
import { type FieldValues, type UseFormProps, useForm } from "react-hook-form"

/** A dialog with a form that validates on blur and reports all validation errors. */
export function useDialogForm<TFieldValues extends FieldValues>(options: UseFormProps<TFieldValues>) {
  const [isOpen, setIsOpen] = useState(false)

  const form = useForm<TFieldValues>({
    mode: "onBlur",
    criteriaMode: "all",
    ...options,
  })

  return { form, isOpen, setIsOpen }
}
