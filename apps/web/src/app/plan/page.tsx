import type { Metadata } from "next";

export const metadata: Metadata = { title: "Plan your trip" };

// Placeholder for the 4-step trip wizard (#46, #47).
export default function PlanPage() {
  return (
    <section className="mx-auto w-full max-w-3xl px-4 py-12 sm:px-6">
      <h1 className="text-3xl font-bold tracking-tight">Plan your trip</h1>
      <p className="mt-2 text-muted-foreground">The trip wizard will be built here.</p>
    </section>
  );
}
