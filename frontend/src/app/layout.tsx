import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "LedgerPulse · Autonomous African Treasury Command Center",
  description: "Multi-corridor autonomous treasury & liquidity orchestration across MTN MoMo, Airtel, M-Pesa, Stanbic RTGS and USDC on-chain vaults.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="anonymous" />
        <link
          href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600;700&display=swap"
          rel="stylesheet"
        />
      </head>
      <body className="min-h-screen antialiased selection:bg-emerald-500/30">{children}</body>
    </html>
  );
}
