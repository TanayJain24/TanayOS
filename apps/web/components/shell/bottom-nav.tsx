"use client";

import { Suspense } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { motion } from "framer-motion";
import { Activity, Bot, Cpu, FolderOpen, ListChecks, Orbit, Settings } from "lucide-react";
import { cn } from "@/lib/utils";

const ITEMS = [
  { href: "/", label: "Home", icon: Orbit },
  { href: "/agents", label: "Agents", icon: Bot },
  { href: "/tasks", label: "Tasks", icon: ListChecks },
  { href: "/models", label: "Models", icon: Cpu },
  { href: "/files", label: "Files", icon: FolderOpen },
  { href: "/activity", label: "Activity", icon: Activity },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function BottomNav() {
  // usePathname is runtime data on dynamic routes; stream it in so the shell can prerender.
  return (
    <Suspense fallback={<NavBar pathname={null} />}>
      <LiveNav />
    </Suspense>
  );
}

function LiveNav() {
  return <NavBar pathname={usePathname()} />;
}

function NavBar({ pathname }: { pathname: string | null }) {
  const isActive = (href: string) => (pathname == null ? false : href === "/" ? pathname === "/" : pathname.startsWith(href));

  return (
    <nav className="fixed inset-x-0 bottom-4 z-40 flex justify-center px-4">
      <div className="flex items-center gap-0.5 rounded-2xl border border-white/[0.08] bg-[#0b0d12]/85 p-1 shadow-[0_10px_40px_-10px_rgb(0_0_0/0.8)] backdrop-blur-xl">
        {ITEMS.map(({ href, label, icon: Icon }) => {
          const active = isActive(href);
          return (
            <Link
              key={href}
              href={href}
              className={cn(
                "relative flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs transition-colors",
                active ? "text-white" : "text-white/45 hover:text-white/80",
              )}
            >
              {active && (
                <motion.span
                  layoutId="nav-active"
                  className="absolute inset-0 rounded-xl bg-white/[0.07] ring-1 ring-white/[0.08]"
                  transition={{ type: "spring", stiffness: 500, damping: 40 }}
                />
              )}
              <Icon className="relative size-4" />
              <span className={cn("relative hidden md:inline", href === "/" && "md:hidden")}>{label}</span>
            </Link>
          );
        })}
      </div>
    </nav>
  );
}
