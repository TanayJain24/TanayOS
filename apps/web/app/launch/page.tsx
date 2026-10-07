import { Suspense } from "react";
import { LaunchScreen } from "@/components/launch/launch-screen";

export const metadata = { title: "Starting… · TanayOS" };

const one = (v: string | string[] | undefined): string | null => (Array.isArray(v) ? v[0] : v) ?? null;

/** /launch?project=<id>[&url=<full url>|&path=</x>]: starts the project's dev server if needed, waits, redirects. */
export default function LaunchPage({ searchParams }: PageProps<"/launch">) {
  return (
    <Suspense fallback={<div className="fixed inset-0 z-[200] bg-[#07080b]" />}>
      {searchParams.then((q) => (
        <LaunchScreen project={one(q.project)} url={one(q.url)} path={one(q.path)} />
      ))}
    </Suspense>
  );
}
