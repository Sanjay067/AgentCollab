import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AgentCollab — Zero-Trust Agent Network Control",
  description: "Monitor profiles, discovery rankings, validated 3-agent teamwork, trust scores, attacks, and human controls.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
