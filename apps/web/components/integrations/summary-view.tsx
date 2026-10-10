"use client";

import { Page, PageHeader } from "@/components/common/page";
import { DailyCard } from "./briefing/daily-card";
import { WeeklySummaries } from "./briefing/weekly-summaries";

// Daily briefing (preview, send now, schedule) + weekly interview-oriented technical summaries.
export function SummaryView() {
  return (
    <Page>
      <PageHeader
        eyebrow="Briefing"
        title="Summary"
        description="Your morning briefing, and what you built each week — explained the way you'd tell it in an interview."
      />
      <div className="space-y-6">
        <DailyCard />
        <WeeklySummaries />
      </div>
    </Page>
  );
}
