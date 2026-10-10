"use client";

import { Page, PageHeader } from "@/components/common/page";
import { GoogleCard } from "./cards/google-card";
import { GmailCard } from "./cards/gmail-card";
import { TodoistCard } from "./cards/todoist-card";
import { SchoolCard } from "./cards/school-card";
import { DeploysCard } from "./cards/deploys-card";

// Hub for connecting accounts. Each card is owned by its integration (components/integrations/cards/*).
export function IntegrationsView() {
  return (
    <Page>
      <PageHeader
        eyebrow="Connect"
        title="Integrations"
        description="Gmail (read-only), Google Calendar, Todoist, Brightspace & Gradescope deadlines, GitHub/Vercel deploys. Tokens live in your macOS Keychain."
      />
      <div className="space-y-4">
        <GoogleCard />
        <GmailCard />
        <TodoistCard />
        <SchoolCard />
        <DeploysCard />
      </div>
    </Page>
  );
}
