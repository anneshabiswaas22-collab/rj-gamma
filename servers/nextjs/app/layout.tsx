import type { Metadata } from "next";
import "./globals.css";
import "./motion.css";
import "katex/dist/katex.min.css";
import { NextIntlClientProvider } from "next-intl";
import { getLocale, getMessages } from "next-intl/server";
import { getLocaleDir } from "@/i18n/config";
import { Providers } from "./providers";
import { AppDirectionProvider } from "@/components/AppDirectionProvider";
import MixpanelInitializer from "./MixpanelInitializer";
import { Toaster } from "@/components/ui/sonner";
import TailwindBrowserRuntime from "@/components/runtime/TailwindBrowserRuntime";
export const metadata: Metadata = {
  metadataBase: new URL("https://github.com/anneshabiswaas22-collab/rj-gamma"),
  title: "RJ Gamma - Open Source AI presentation generator",
  description:
    "Open-source AI presentation generator with custom layouts, multi-model support (OpenAI, Gemini, Ollama), and PDF/PPTX export. A free Gamma alternative.",
  icons: { icon: "/rj-gamma-icon.svg", apple: "/apple-icon.png" },
  manifest: "/manifest.webmanifest",
  keywords: [
    "AI presentation generator",
    "data storytelling",
    "data visualization tool",
    "AI data presentation",
    "presentation generator",
    "data to presentation",
    "interactive presentations",
    "professional slides",
  ],
  openGraph: {
    title: "RJ Gamma - Open Source AI presentation generator",
    description:
      "Open-source AI presentation generator with custom layouts, multi-model support (OpenAI, Gemini, Ollama), and PDF/PPTX export. A free Gamma alternative.",
    url: "https://github.com/anneshabiswaas22-collab/rj-gamma",
    siteName: "RJ Gamma",
    images: [
      {
        url: "https://raw.githubusercontent.com/anneshabiswaas22-collab/rj-gamma/main/servers/nextjs/public/rj-gamma-card.png",
        width: 1200,
        height: 630,
        alt: "RJ Gamma Logo",
      },
    ],
    type: "website",
    locale: "en_US",
  },
  alternates: {
    canonical: "https://github.com/anneshabiswaas22-collab/rj-gamma",
  },
  twitter: {
    card: "summary_large_image",
    title: "RJ Gamma - Open Source AI presentation generator",
    description:
      "Open-source AI presentation generator with custom layouts, multi-model support (OpenAI, Gemini, Ollama), and PDF/PPTX export. A free Gamma alternative.",
    images: ["https://raw.githubusercontent.com/anneshabiswaas22-collab/rj-gamma/main/servers/nextjs/public/rj-gamma-card.png"],
  },
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const [locale, messages] = await Promise.all([getLocale(), getMessages()]);
  const dir = getLocaleDir(locale);

  return (
    <html lang={locale} dir={dir}>
      <body className="antialiased">
        <NextIntlClientProvider locale={locale} messages={messages}>
          <AppDirectionProvider dir={dir}>
            <Providers>
              <MixpanelInitializer>

                {children}

              </MixpanelInitializer>
            </Providers>
          </AppDirectionProvider>
        </NextIntlClientProvider>
        <TailwindBrowserRuntime />
        <Toaster position="top-center" />
      </body>
    </html>
  );
}
