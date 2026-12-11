import "./globals.css";
import type { ReactNode } from "react";

export const metadata = {
  title: "AutoSRE — the open-source AI on-call engineer",
  description: "AutoSRE detects production incidents, finds the root cause, tests a fix in a sandbox and opens a pull request with a postmortem.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
