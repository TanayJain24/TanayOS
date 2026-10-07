"use client";

import { useEffect } from "react";
import { Toaster } from "sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { startConnection } from "@/lib/live";

export function Providers({ children }: { children: React.ReactNode }) {
  useEffect(() => startConnection(), []);

  return (
    <TooltipProvider delay={150}>
      {children}
      <Toaster
        theme="dark"
        position="bottom-right"
        offset={{ bottom: 84, right: 20 }}
        toastOptions={{
          classNames: {
            toast: "!bg-[#0f1117] !border-white/10 !text-white/90 !rounded-xl",
            description: "!text-white/55",
          },
        }}
      />
    </TooltipProvider>
  );
}
