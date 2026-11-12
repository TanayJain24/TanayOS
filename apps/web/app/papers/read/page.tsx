import { Suspense } from "react";
import { PaperReader } from "@/components/integrations/papers/paper-reader";

export const metadata = { title: "Reading · TanayOS" };

export default function Page() {
  return (
    <Suspense fallback={null}>
      <PaperReader />
    </Suspense>
  );
}
