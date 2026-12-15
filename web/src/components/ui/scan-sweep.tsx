import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/**
 * While a file is being read, its content dims a little and a soft band of light sweeps across it from one corner to the
 * other, the way a photo does while it is being scanned. Only opacity and transform move, so it costs nothing to paint on old
 * hardware, and with reduced motion the sweep is off and only the dimming and the label remain.
 */
export function ScanSweep({ active, label, className, children }: { active: boolean; label: string; className?: string; children: ReactNode }) {
  return (
    <div className={cn('relative', className)} aria-busy={active || undefined}>
      <div className={cn('h-full transition-opacity duration-200', active && 'opacity-60')}>{children}</div>
      {active && (
        <>
          <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden rounded-md">
            <div className="absolute -left-full -top-full size-[300%] animate-[scan-sweep_1.8s_ease-in-out_infinite] bg-linear-135 from-transparent from-44% via-primary/35 via-50% to-transparent to-56% motion-reduce:animate-none" />
          </div>
          <p role="status" className="pointer-events-none absolute inset-x-0 top-2 mx-auto w-fit rounded-full border bg-card px-3 py-1 text-xs text-muted-foreground shadow-sm">
            {label}
          </p>
        </>
      )}
    </div>
  )
}
