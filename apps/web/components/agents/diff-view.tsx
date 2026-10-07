import { cn } from "@/lib/utils";

function lineClass(line: string) {
  if (line.startsWith("+++") || line.startsWith("---")) return "text-white/50";
  if (line.startsWith("diff --git")) return "mt-3 border-t border-white/[0.06] pt-3 text-white/90 font-medium first:mt-0 first:border-0 first:pt-0";
  if (line.startsWith("@@")) return "text-[#7c9cff] bg-[#7c9cff]/[0.06]";
  if (line.startsWith("+")) return "text-[#86efac] bg-[#4ade80]/[0.07]";
  if (line.startsWith("-")) return "text-[#fca5a5] bg-[#f87171]/[0.07]";
  if (/^(index|new file|deleted file|similarity|rename)/.test(line)) return "text-white/30";
  return "text-white/55";
}

export function DiffView({ diff }: { diff: string }) {
  if (!diff.trim()) return <div className="py-10 text-center font-mono text-xs text-white/35">No changes.</div>;
  const lines = diff.replace(/\n$/, "").split("\n");
  const files = lines.filter((l) => l.startsWith("diff --git")).length;
  const adds = lines.filter((l) => l.startsWith("+") && !l.startsWith("+++")).length;
  const dels = lines.filter((l) => l.startsWith("-") && !l.startsWith("---")).length;
  return (
    <div>
      <div className="mb-3 flex gap-3 font-mono text-[11px] text-white/45">
        <span>{files} file{files === 1 ? "" : "s"}</span>
        <span className="text-[#86efac]">+{adds}</span>
        <span className="text-[#fca5a5]">−{dels}</span>
      </div>
      <pre className="overflow-x-auto font-mono text-[12px] leading-[1.6]">
        {lines.map((l, i) => (
          <div key={i} className={cn("-mx-3 px-3 whitespace-pre", lineClass(l))}>
            {l || " "}
          </div>
        ))}
      </pre>
    </div>
  );
}
