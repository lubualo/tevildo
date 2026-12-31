/**
 * Display formatting, Argentine locale. Display only: money stays an exact
 * decimal string (or the API's number) everywhere else, and the backend owns
 * every sum and comparison.
 */

const LOCALE = "es-AR";

const arsFormatter = new Intl.NumberFormat(LOCALE, {
  style: "currency",
  currency: "ARS",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const arsWholeFormatter = new Intl.NumberFormat(LOCALE, {
  style: "currency",
  currency: "ARS",
  minimumFractionDigits: 0,
  maximumFractionDigits: 0,
});

const usdFormatter = new Intl.NumberFormat(LOCALE, {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 0,
  maximumFractionDigits: 0,
});

const percentFormatter = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const numberFormatter = new Intl.NumberFormat(LOCALE);

/** "$ 1.234.567,89" */
export function formatArs(value: string | number): string {
  return arsFormatter.format(Number(value));
}

/** "$ 1.234.568": whole pesos, for approximations where cents would be false precision. */
export function formatArsWhole(value: string | number): string {
  return arsWholeFormatter.format(Number(value));
}

/** "US$ 742": whole dollars, since it is a reference at one day's rate. */
export function formatUsd(value: number): string {
  return usdFormatter.format(value);
}

/** An amount in an invoice's own currency, with cents: "US$ 3.000,00", "€ 120,50". */
export function formatInCurrency(value: string | number, currency: string): string {
  return new Intl.NumberFormat(LOCALE, {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(value));
}

const MONTHS_PER_YEAR = 12;

/** An annual amount spread evenly over the year (display only, an approximation). */
export function perMonth(annual: string | number): number {
  return Number(annual) / MONTHS_PER_YEAR;
}

/** ARS → US$ at `rate` (ARS per USD). Display-only arithmetic, never stored. */
export function arsToUsd(ars: string | number, rate: string): number {
  return Number(ars) / Number(rate);
}

/** "12,5 %" */
export function formatPercent(value: number): string {
  return `${percentFormatter.format(value)} %`;
}

/** Plain number with thousands separators: "1.200" */
export function formatNumber(value: number): string {
  return numberFormatter.format(value);
}

/** An invoice number as ARCA prints it: (2, 12) → "00002-00000012". */
export function formatInvoiceNumber(pointOfSale: number, number: number): string {
  return `${String(pointOfSale).padStart(5, "0")}-${String(number).padStart(8, "0")}`;
}

/** ISO date (YYYY-MM-DD) → "14/12/2026", without timezone conversions. */
export function formatDate(iso: string): string {
  const [year, month, day] = iso.slice(0, 10).split("-");
  return `${day}/${month}/${year}`;
}

const TIME_ZONE = "America/Argentina/Buenos_Aires";

function parseTimestamp(iso: string): Date {
  // Backend timestamps without an offset are UTC (naive UTC in the database)
  return new Date(/[zZ]|[+-]\d{2}:\d{2}$/.test(iso) ? iso : `${iso}Z`);
}

/** A UTC timestamp → its day in Argentina, "14/12/2026". */
export function formatTimestampDate(iso: string): string {
  return parseTimestamp(iso).toLocaleDateString(LOCALE, {
    timeZone: TIME_ZONE,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}

/** A UTC timestamp → "14/12/2026 11:01" in Argentina. */
export function formatDateTime(iso: string): string {
  return parseTimestamp(iso).toLocaleString(LOCALE, {
    timeZone: TIME_ZONE,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Today's date in Argentina as YYYY-MM-DD (the default date of a new invoice). */
export function argentinaToday(now: Date = new Date()): string {
  // en-CA writes dates as YYYY-MM-DD
  return now.toLocaleDateString("en-CA", { timeZone: TIME_ZONE });
}

const rateFormatter = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 6 });

/** ARCA's exchange rate, pesos per unit: "$ 1.191,384" (up to its 6 decimals, trailing zeros dropped). */
export function formatRate(rate: string): string {
  return `$ ${rateFormatter.format(Number(rate))}`;
}
