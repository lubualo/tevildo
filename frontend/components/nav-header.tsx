"use client";

/**
 * App navigation. From `md` up: one top bar with text links. Below: a slim
 * top bar with the page name, and a bottom tab bar within thumb reach.
 */
import Link from "next/link";
import Image from "next/image";
import { usePathname } from "next/navigation";
import { FileText, House, Layers, LogOut, Settings } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { logout } from "@/lib/api";
import { cn } from "@/lib/utils";

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
}

const NAV_ITEMS: NavItem[] = [
  { href: "/", label: "Resumen", icon: House },
  { href: "/invoices", label: "Facturas", icon: FileText },
  { href: "/monotributo", label: "Categorías", icon: Layers },
  { href: "/settings", label: "Ajustes", icon: Settings },
];

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

function currentLabel(pathname: string): string {
  return NAV_ITEMS.find((item) => isActive(pathname, item.href))?.label ?? "";
}

function Logo() {
  return (
    <Link href="/" className="flex items-center gap-2.5 rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none">
      <Image src="/tevildo-logo.svg" alt="" width={28} height={28} />
      <span className="text-base font-semibold tracking-tight">Tevildo</span>
    </Link>
  );
}

export function NavHeader() {
  const pathname = usePathname();
  if (pathname === "/login") {
    return (
      <header className="border-b bg-surface">
        <div className="mx-auto flex h-14 max-w-6xl items-center px-4 sm:px-6 lg:px-8">
          <Logo />
        </div>
      </header>
    );
  }

  return (
    <>
      <header className="sticky top-0 z-40 border-b bg-surface/95 backdrop-blur supports-[backdrop-filter]:bg-surface/80">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <Logo />
            <span className="text-sm text-muted-foreground md:hidden" aria-hidden="true">
              {currentLabel(pathname)}
            </span>
          </div>

          <nav aria-label="Principal" className="hidden items-center gap-1 md:flex">
            {NAV_ITEMS.map((item) => {
              const active = isActive(pathname, item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "rounded-md px-3 py-1.5 text-sm transition-colors focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none",
                    active ? "bg-wash font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {item.label}
                </Link>
              );
            })}
            <Button variant="ghost" size="sm" onClick={logout} className="ml-2 text-muted-foreground">
              <LogOut aria-hidden="true" />
              Salir
            </Button>
          </nav>
        </div>
      </header>

      <nav
        aria-label="Principal"
        className="fixed inset-x-0 bottom-0 z-40 border-t bg-surface pb-[env(safe-area-inset-bottom)] md:hidden"
      >
        <ul className="grid grid-cols-4">
          {NAV_ITEMS.map((item) => {
            const active = isActive(pathname, item.href);
            const Icon = item.icon;
            return (
              <li key={item.href}>
                <Link
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "flex h-16 flex-col items-center justify-center gap-1 text-xs focus-visible:bg-wash focus-visible:outline-none",
                    active ? "font-medium text-celeste" : "text-muted-foreground",
                  )}
                >
                  <Icon className="size-5" strokeWidth={active ? 2.25 : 1.75} aria-hidden="true" />
                  {item.label}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>
    </>
  );
}
