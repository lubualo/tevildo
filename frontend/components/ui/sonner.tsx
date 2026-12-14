"use client"

import { Toaster as Sonner, type ToasterProps } from "sonner"

/** App-wide toasts (success and failure feedback after an action). */
function Toaster(props: ToasterProps) {
  return (
    <Sonner
      position="top-center"
      toastOptions={{
        classNames: {
          toast: "!bg-surface !text-foreground !border-rule !rounded-panel !shadow-md !font-sans",
          description: "!text-muted-foreground",
          success: "[&_[data-icon]]:!text-status-ok",
          error: "[&_[data-icon]]:!text-status-danger",
        },
      }}
      {...props}
    />
  )
}

export { Toaster }
