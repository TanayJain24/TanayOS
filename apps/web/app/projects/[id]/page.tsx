import { Suspense } from "react";
import { ProjectDetail } from "@/components/projects/project-detail";

export const metadata = { title: "Project · TanayOS" };

export default function ProjectPage({ params }: PageProps<"/projects/[id]">) {
  return (
    <Suspense fallback={null}>
      {params.then(({ id }) => (
        <ProjectDetail id={decodeURIComponent(id)} />
      ))}
    </Suspense>
  );
}
