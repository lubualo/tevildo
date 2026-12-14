import type { Metadata, Viewport } from "next";
import { IBM_Plex_Sans } from "next/font/google";
import "./globals.css";
import { NavHeader } from "@/components/nav-header";
import { Footer } from "@/components/footer";
import { Toaster } from "@/components/ui/sonner";

const plexSans = IBM_Plex_Sans({
  variable: "--font-plex-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600"],
});

export const metadata: Metadata = {
  title: "Tevildo",
  description: "Tus facturas y tu Monotributo, al día",
  icons: {
    icon: "/tevildo-logo.svg",
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#ffffff",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="es-AR">
      <body className={`${plexSans.variable} font-sans antialiased min-h-dvh flex flex-col`}>
        <NavHeader />
        {/* Bottom padding keeps content clear of the mobile tab bar */}
        <main className="flex-1 pb-[calc(5rem+env(safe-area-inset-bottom))] md:pb-0">{children}</main>
        <Footer />
        <Toaster />
      </body>
    </html>
  );
}
