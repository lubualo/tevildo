import Image from "next/image";

export function Footer() {
  return (
    <footer className="hidden border-t py-4 md:block">
      <div className="mx-auto flex max-w-6xl items-center justify-center gap-2 px-8 text-xs text-muted-foreground">
        <span>Hecho por</span>
        <Image
          src="/panthra-logo-light.svg"
          alt="Panthra"
          width={40}
          height={10}
          className="opacity-70 transition-opacity hover:opacity-100"
        />
      </div>
    </footer>
  );
}
