import type { Metadata, Viewport } from "next";
import { GeistSans } from "geist/font/sans";
import { GeistMono } from "geist/font/mono";
import "@xterm/xterm/css/xterm.css";
import "./globals.css";
import { Providers } from "@/components/providers";
import { TopBar } from "@/components/shell/top-bar";
import { Sidebar } from "@/components/shell/sidebar";
import { ProjectRail } from "@/components/shell/project-rail";
import { StaleRegion } from "@/components/shell/offline-banner";

export const metadata: Metadata = {
  title: "TanayOS",
  description: "Local-first personal AI command center",
};

export const viewport: Viewport = {
  themeColor: "#07080b",
  colorScheme: "dark",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // the TanayOS Verify extension marks <html data-tanayos-extension="1"> before hydration
    <html lang="en" suppressHydrationWarning className={`dark ${GeistSans.variable} ${GeistMono.variable} h-full antialiased`}>
      <body className="min-h-full font-sans">
        <Providers>
          <div className="flex min-h-dvh">
            <Sidebar />
            <div className="flex min-w-0 flex-1 flex-col">
              <TopBar />
              <StaleRegion className="flex flex-1 flex-col">{children}</StaleRegion>
            </div>
            <ProjectRail />
          </div>
        </Providers>
      </body>
    </html>
  );
}
