import type { Metadata } from "next";

export const metadata: Metadata = { title: "Your trip" };

// Placeholder for the generated itinerary: loading/error states (#48), timeline (#49), map (#50).
export default function TripPage() {
  return (
    <section className="mx-auto w-full max-w-6xl px-4 py-12 sm:px-6">
      <h1 className="text-3xl font-bold tracking-tight">Your trip</h1>
      <p className="mt-2 text-muted-foreground">The generated itinerary will be shown here.</p>
    </section>
  );
}
