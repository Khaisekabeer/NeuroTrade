import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { Toaster } from "@/components/ui/toaster";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "Neuro Trade — Trading Terminal",
  description: "Multi-agent tool-calling crypto trading terminal with neural network forecasting and live Bitget integration.",
  keywords: ["crypto trading", "trading bot", "neural network", "Bitget", "multi-agent", "TradingView", "Neuro Trade"],
  authors: [{ name: "Neuro Trade" }],
  icons: {
    icon: "/logo.svg",
  },
  openGraph: {
    title: "Neuro Trade — Trading Terminal",
    description: "Multi-agent crypto trading terminal",
    siteName: "Neuro Trade",
    type: "website",
  },
  twitter: {
    card: "summary_large_image",
    title: "Neuro Trade — Trading Terminal",
    description: "Multi-agent crypto trading terminal",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <body
        className={`${inter.variable} ${jetbrainsMono.variable} font-sans antialiased bg-zinc-950 text-zinc-100 selection:bg-emerald-500/25 selection:text-emerald-200`}
      >
        {children}
        <Toaster />
      </body>
    </html>
  );
}
