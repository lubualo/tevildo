"use client";

/**
 * The ARS/US$ switch (Resumen and Categorías). US$ is a reference at the
 * latest stored dólar MEP: ARS ÷ rate, for display only. The choice is
 * remembered on this device; the rate and its date are always shown.
 */
import { createContext, useContext, useEffect, useState, useSyncExternalStore } from "react";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { loadJson } from "@/lib/api";
import { arsToUsd, formatArs, formatArsWhole, formatDate, formatUsd, perMonth } from "@/lib/format";
import { type UsdReference, usdReferenceSchema } from "@/lib/schemas/fx";
import { cn } from "@/lib/utils";

export type Currency = "ARS" | "USD";

const STORAGE_KEY = "tevildo.currency";
const CHANGE_EVENT = "tevildo-currency-change";

function readStoredCurrency(): Currency {
  return window.localStorage.getItem(STORAGE_KEY) === "USD" ? "USD" : "ARS";
}

function storeCurrency(currency: Currency) {
  window.localStorage.setItem(STORAGE_KEY, currency);
  window.dispatchEvent(new Event(CHANGE_EVENT));
}

function subscribe(onChange: () => void) {
  window.addEventListener(CHANGE_EVENT, onChange);
  window.addEventListener("storage", onChange); // other tabs
  return () => {
    window.removeEventListener(CHANGE_EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

type RateState =
  | { status: "loading" }
  | { status: "ready"; reference: UsdReference }
  | { status: "unavailable"; message: string };

interface CurrencyContextValue {
  /** What amounts are shown in: US$ only when chosen and a rate exists. */
  currency: Currency;
  chosen: Currency;
  choose: (currency: Currency) => void;
  rate: RateState;
}

const CurrencyContext = createContext<CurrencyContextValue | null>(null);

async function requestRate(): Promise<RateState> {
  const result = await loadJson<unknown>("/api/fx/usd", "No se pudo obtener la cotización del dólar");
  if (result.error !== null || result.data === null) {
    return { status: "unavailable", message: result.error ?? "No hay cotización del dólar disponible." };
  }
  const parsed = usdReferenceSchema.safeParse(result.data);
  return parsed.success
    ? { status: "ready", reference: parsed.data }
    : { status: "unavailable", message: "La cotización del dólar llegó en un formato inesperado." };
}

export function CurrencyProvider({ children }: { children: React.ReactNode }) {
  const chosen = useSyncExternalStore<Currency>(subscribe, readStoredCurrency, () => "ARS");
  const [rate, setRate] = useState<RateState>({ status: "loading" });

  useEffect(() => {
    // State is applied in the promise callback, not in the effect body
    requestRate().then(setRate);
  }, []);

  const currency: Currency = chosen === "USD" && rate.status === "ready" ? "USD" : "ARS";
  return (
    <CurrencyContext.Provider value={{ currency, chosen, choose: storeCurrency, rate }}>
      {children}
    </CurrencyContext.Provider>
  );
}

function useCurrency(): CurrencyContextValue | null {
  return useContext(CurrencyContext);
}

/**
 * Formats an ARS amount in the chosen currency (plain ARS outside a
 * provider). `whole` drops the cents of ARS amounts that are approximations.
 */
export function useMoneyFormatter({ whole = false }: { whole?: boolean } = {}): (ars: string | number) => string {
  const context = useCurrency();
  if (context?.currency === "USD" && context.rate.status === "ready") {
    const { rate } = context.rate.reference;
    return (ars) => formatUsd(arsToUsd(ars, rate));
  }
  return whole ? formatArsWhole : formatArs;
}

/** An ARS amount, shown in the chosen currency. */
export function Money({ ars, className }: { ars: string | number; className?: string }) {
  const format = useMoneyFormatter();
  return <span className={cn("tabular-nums", className)}>{format(ars)}</span>;
}

/** "≈ $ 1.028.000 por mes": an annual limit spread over 12 months, in the chosen currency. */
export function PerMonth({ annual, className }: { annual: string | number; className?: string }) {
  const format = useMoneyFormatter({ whole: true });
  return (
    <span className={cn("tabular-nums", className)} data-testid="per-month">
      ≈ {format(perMonth(annual))} por mes
    </span>
  );
}

function RateNote({ rate }: { rate: RateState }) {
  if (rate.status === "loading") {
    return <span>Buscando la cotización del dólar…</span>;
  }
  if (rate.status === "unavailable") {
    return <span>{rate.message} Los importes se muestran en pesos.</span>;
  }
  const { reference } = rate;
  return (
    <span>
      Dólar MEP {formatArs(reference.rate)}, del {formatDate(reference.quote_date)}
      {reference.stale && " (última cotización guardada: no se pudo actualizar)"}
    </span>
  );
}

/** Segmented ARS / US$ control with the rate it uses underneath. */
export function CurrencySwitch({ className }: { className?: string }) {
  const context = useCurrency();
  if (!context) return null;
  const { chosen, choose, rate } = context;
  const usdAvailable = rate.status === "ready";

  return (
    <div className={cn("flex flex-col items-start gap-1.5 sm:items-end", className)}>
      <ToggleGroup
        type="single"
        value={usdAvailable ? chosen : "ARS"}
        onValueChange={(value) => value && choose(value as Currency)}
        aria-label="Moneda de los importes"
      >
        <ToggleGroupItem value="ARS" aria-label="Pesos">
          ARS
        </ToggleGroupItem>
        <ToggleGroupItem value="USD" aria-label="Dólares (referencia MEP)" disabled={!usdAvailable}>
          US$
        </ToggleGroupItem>
      </ToggleGroup>
      <p className="text-xs text-muted-foreground sm:text-right" data-testid="usd-rate-note">
        <RateNote rate={rate} />
      </p>
    </div>
  );
}

/** One-line reminder under US$ figures (only while US$ is shown). */
export function UsdDisclaimer({ className }: { className?: string }) {
  const context = useCurrency();
  if (context?.currency !== "USD" || context.rate.status !== "ready") return null;
  return (
    <p className={cn("text-xs text-muted-foreground", className)}>
      Importes en US$ como referencia: pesos al dólar MEP del {formatDate(context.rate.reference.quote_date)}.
      Los cálculos de ARCA son siempre en pesos.
    </p>
  );
}
