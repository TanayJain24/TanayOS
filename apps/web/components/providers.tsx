"use client";

import { useEffect } from "react";
import { Toaster } from "sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { startConnection } from "@/lib/live";
import { TaskDoneNotifier } from "@/components/shell/task-done";
import { useLoadEffectsSettings } from "@/lib/effects";
import { CommandPalette } from "@/components/shell/command-palette";
import { FocusMode } from "@/components/shell/focus-mode";
import { BootSequence } from "@/components/shell/boot-sequence";
import { KeybindHandlers } from "@/components/shell/keybind-handlers";
import { listenForInstallPrompt } from "@/lib/install";

export function Providers({ children }: { children: React.ReactNode }) {
  useEffect(() => startConnection(), []);
  useEffect(() => listenForInstallPrompt(), []);
  useLoadEffectsSettings();

  return (
    <TooltipProvider delay={150}>
      {children}
      <TaskDoneNotifier />
      <CommandPalette />
      <FocusMode />
      <KeybindHandlers />
      <BootSequence />
      <Toaster
        theme="dark"
        position="bottom-right"
        // sits above the pinned chat composer, left of the project rail
        offset={{ bottom: 120, right: 168 }}
        mobileOffset={{ bottom: 112, left: 12, right: 12 }}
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
