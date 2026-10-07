"use client";

import { useState } from "react";
import { Plus } from "lucide-react";
import { useStore, isAgentActive } from "@/lib/store";
import { Page, PageHeader, Section, Empty } from "@/components/common/page";
import { Button } from "@/components/ui/button";
import { AgentRow } from "./agent-row";
import { StartAgentDialog } from "./start-agent-dialog";

export function AgentsView() {
  const agents = useStore((s) => s.agents);
  const projects = useStore((s) => s.projects);
  const [open, setOpen] = useState(false);
  const active = agents.filter(isAgentActive);
  const past = agents.filter((a) => !isAgentActive(a)).sort((a, b) => ((b.started_at ?? "") > (a.started_at ?? "") ? 1 : -1));
  const projectOf = (id: string | null) => projects.find((p) => p.id === id);

  return (
    <Page>
      <PageHeader
        eyebrow="agents"
        title="Agents"
        description={`${active.length} running · ${agents.length} total`}
        actions={
          <Button size="sm" onClick={() => setOpen(true)}>
            <Plus /> Start agent
          </Button>
        }
      />
      <div className="space-y-5">
        <Section title="Active">
          {active.length ? active.map((a) => <AgentRow key={a.id} agent={a} project={projectOf(a.project_id)} />) : <Empty>No agents running.</Empty>}
        </Section>
        <Section title="History">
          {past.length ? past.map((a) => <AgentRow key={a.id} agent={a} project={projectOf(a.project_id)} />) : <Empty>Nothing yet.</Empty>}
        </Section>
      </div>
      <StartAgentDialog open={open} onOpenChange={setOpen} />
    </Page>
  );
}
