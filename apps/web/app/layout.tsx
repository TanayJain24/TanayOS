import type { Metadata, Viewport } from "next";
import { GeistSans } from "geist/font/sans";
import { GeistMono } from "geist/font/mono";
import "@xterm/xterm/css/xterm.css";
import "./globals.css";
import { Providers } from "@/components/providers";
import { TopBar } from "@/components/shell/top-bar";
import { BottomNav } from "@/components/shell/bottom-nav";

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
    <html lang="en" className={`dark ${GeistSans.variable} ${GeistMono.variable} h-full antialiased`}>
      <body className="flex min-h-full flex-col font-sans">
        <Providers>
          <TopBar />
          <main className="flex flex-1 flex-col pb-20">{children}</main>
          <BottomNav />
        </Providers>
      </body>
    </html>
  );
}
