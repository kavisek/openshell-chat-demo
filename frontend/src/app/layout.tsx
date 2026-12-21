import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "OpenShell Chat",
  description: "Chat with a Crusoe-hosted model through NeMo Agent Toolkit, with tool calls in OpenShell sandboxes.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
