import { cn } from "@/lib/utils"

/** Placeholder block while data loads (static: no shimmer, motion stays for actions). */
function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return <div data-slot="skeleton" aria-hidden="true" className={cn("rounded-md bg-rule/60", className)} {...props} />
}

export { Skeleton }
