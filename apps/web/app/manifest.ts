import type { MetadataRoute } from "next";

// Web app manifest (served at /manifest.webmanifest): lets Chrome "Install TanayOS" as its own window + Dock icon.
// Icons are generated PNGs in public/icons (the sidebar orbit mark on #07080b).
export default function manifest(): MetadataRoute.Manifest {
  return {
    id: "/",
    name: "TanayOS",
    short_name: "TanayOS",
    description: "Local-first personal AI command center",
    start_url: "/",
    scope: "/",
    display: "standalone",
    display_override: ["window-controls-overlay", "standalone"],
    background_color: "#07080b",
    theme_color: "#07080b",
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/icon-maskable-192.png", sizes: "192x192", type: "image/png", purpose: "maskable" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
