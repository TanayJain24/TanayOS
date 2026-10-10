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
import { AmbientBackground } from "@/components/shell/ambient-background";
import { CursorGlow } from "@/components/shell/cursor-glow";
import { BOOT_SCRIPT } from "@/components/shell/boot-script";

export const metadata: Metadata = {
  title: "TanayOS",
  description: "Local-first personal AI command center",
  applicationName: "TanayOS",
  icons: { apple: "/icons/apple-touch-icon.png" },
  appleWebApp: { capable: true, title: "TanayOS", statusBarStyle: "black-translucent" },
};

export const viewport: Viewport = {
  themeColor: "#07080b",
  colorScheme: "dark",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // the TanayOS Verify extension marks <html data-tanayos-extension="1"> before hydration
    <html lang="en" suppressHydrationWarning className={`dark ${GeistSans.variable} ${GeistMono.variable} h-full antialiased`}>
      <head>
        {/* decides before first paint whether this session plays the boot sequence (sets <html data-booting>) */}
        <script dangerouslySetInnerHTML={{ __html: BOOT_SCRIPT }} />
      </head>
      <body className="min-h-full font-sans">
        <AmbientBackground />
        <CursorGlow />
        <Providers>
          <div className="flex min-h-dvh">
            <div data-shell="sidebar" className="contents">
              <Sidebar />
            </div>
            <div data-shell="main" className="flex min-w-0 flex-1 flex-col">
              <TopBar />
              <StaleRegion className="flex flex-1 flex-col">{children}</StaleRegion>
            </div>
            <div data-shell="rail" className="contents">
              <ProjectRail />
            </div>
          </div>
        </Providers>
      </body>
    </html>
  );
}
