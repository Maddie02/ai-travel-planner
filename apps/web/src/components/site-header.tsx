import Link from "next/link";

export function SiteHeader() {
  return (
    <header className="border-b">
      <div className="mx-auto flex h-16 w-full max-w-6xl items-center px-4 sm:px-6">
        <Link href="/" className="text-lg font-semibold tracking-tight">
          AI Travel Planner
        </Link>
      </div>
    </header>
  );
}
