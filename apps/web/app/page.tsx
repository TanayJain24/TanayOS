import { Orbit } from "@/components/home/orbit";
import { HomeChat } from "@/components/home/home-chat";

export default function HomePage() {
  return (
    <div className="flex h-[calc(100dvh-3.5rem-5rem)] min-h-[480px] flex-col">
      {/* orbit measures this box and fits itself inside it */}
      <div className="relative min-h-0 flex-1">
        <Orbit />
      </div>
      <div className="mx-auto w-full max-w-2xl shrink-0 px-4 pt-2 pb-3 sm:px-5">
        <HomeChat />
      </div>
    </div>
  );
}
