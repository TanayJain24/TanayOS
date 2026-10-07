import { Suspense } from "react";
import { AgentDetail } from "@/components/agents/agent-detail";

export const metadata = { title: "Agent · TanayOS" };

export default function AgentPage({ params }: PageProps<"/agents/[id]">) {
  return (
    <Suspense fallback={null}>
      {params.then(({ id }) => (
        <AgentDetail id={decodeURIComponent(id)} />
      ))}
    </Suspense>
  );
}
