import type { Metadata } from "next";
import SessionProvider from "@/components/Session";
import NotificationProvider from "@/components/Notifications";
import { TooltipProvider } from "@/components/ui/tooltip";
import "./globals.css";
import "./ui.css";

export const metadata: Metadata = {
  title: "LeadBerry CRM",
  description: "Organization CRM with secure lead and role management",
  icons: { icon: "/brand-mark.svg", shortcut: "/brand-mark.svg" },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <TooltipProvider><SessionProvider><NotificationProvider>{children}</NotificationProvider></SessionProvider></TooltipProvider>
      </body>
    </html>
  );
}
