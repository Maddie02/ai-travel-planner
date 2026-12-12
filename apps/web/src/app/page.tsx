import Link from "next/link";

import { buttonVariants } from "@/components/ui/button";

// Placeholder landing page; the real one is built in #45.
export default function HomePage() {
  return (
    <section className="mx-auto flex w-full max-w-3xl flex-1 flex-col items-center justify-center gap-6 px-4 py-16 text-center sm:px-6">
      <h1 className="text-4xl font-bold tracking-tight sm:text-5xl">Plan your city trip</h1>
      <p className="max-w-xl text-lg text-muted-foreground">
        Answer a few questions and get a day-by-day itinerary with real places, estimated travel
        times, and a map.
      </p>
      <Link href="/plan" className={buttonVariants({ size: "lg" })}>
        Start planning
      </Link>
    </section>
  );
}
