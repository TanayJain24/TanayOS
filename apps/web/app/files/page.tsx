import { FolderOpen } from "lucide-react";
import { Page, PageHeader } from "@/components/common/page";

export const metadata = { title: "Files · TanayOS" };

export default function FilesPage() {
  return (
    <Page>
      <PageHeader eyebrow="files" title="Files" />
      <div className="panel flex flex-col items-center justify-center gap-3 py-24 text-center">
        <div className="rounded-full border border-white/[0.08] p-4 text-white/30">
          <FolderOpen className="size-6" />
        </div>
        <p className="text-sm text-white/60">File organization is coming in Phase 7.</p>
        <p className="max-w-sm text-xs text-white/35">Browse, tag and route files across projects — local only, nothing leaves this machine.</p>
      </div>
    </Page>
  );
}
