import { Orbit } from "@/components/home/orbit";

export const metadata = { title: "Projects · TanayOS" };

export default function ProjectsPage() {
  return (
    <div className="relative h-[calc(100dvh-3.5rem)] min-h-[480px]">
      {/* orbit measures this box and fits itself inside it */}
      <Orbit />
    </div>
  );
}
