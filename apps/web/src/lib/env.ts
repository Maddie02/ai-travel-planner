// Public (browser-visible) configuration only. Never put API keys here:
// every NEXT_PUBLIC_* value is bundled into client code.
export const env = {
  apiUrl: process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
  useMocks: process.env.NEXT_PUBLIC_USE_MOCKS === "true",
} as const;
