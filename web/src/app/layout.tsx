import type { Metadata } from "next";
import "./globals.css";
import { NavBar } from "@/components/NavBar";

export const metadata: Metadata = {
  title: "Live Event Ticketing Platform",
  description: "Data-driven seat holds, exact integer-poisha pricing, live WebSockets & reports.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">
        <NavBar />
        <main className="mx-auto max-w-6xl px-3 py-5 sm:px-6">{children}</main>
      </body>
    </html>
  );
}
