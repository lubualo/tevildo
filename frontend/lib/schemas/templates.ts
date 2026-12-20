/** Invoice templates (/api/templates), validated at the boundary. */
import { z } from "zod";

export const invoiceTypeSchema = z.enum(["E", "C"]);
export const servicePeriodSchema = z.enum(["previous_month", "current_month"]);

export const templateSchema = z.object({
  id: z.string(),
  name: z.string(),
  invoice_type: invoiceTypeSchema,
  point_of_sale: z.number().int(),
  client_name: z.string(),
  client_address: z.string().nullable(),
  /** Factura E: ARCA's country code, the client's tax ID abroad and the invoice language. */
  client_country: z.number().int().nullable(),
  client_tax_id: z.string().nullable(),
  language: z.number().int().nullable(),
  /** Factura C: ARCA's document type, the number and the client's IVA condition. */
  doc_type: z.number().int().nullable(),
  doc_number: z.string().nullable(),
  iva_condition: z.number().int().nullable(),
  currency: z.enum(["USD", "ARS"]),
  description: z.string(),
  /** Decimal string, in `currency`. Null: typed on every invoice. */
  amount: z.string().nullable(),
  payment_days: z.number().int(),
  service_period: servicePeriodSchema,
  created_at: z.string(),
  updated_at: z.string(),
  archived_at: z.string().nullable(),
});

export const templateListSchema = z.array(templateSchema);

const codeListSchema = z.array(z.object({ id: z.number().int(), name: z.string() }));

/** ARCA's code lists the template form offers (GET /api/templates/codes). */
export const templateCodesSchema = z.object({
  countries: codeListSchema,
  languages: codeListSchema,
  doc_types: codeListSchema,
  iva_conditions: codeListSchema,
});

export type InvoiceType = z.infer<typeof invoiceTypeSchema>;
export type ServicePeriod = z.infer<typeof servicePeriodSchema>;
export type InvoiceTemplate = z.infer<typeof templateSchema>;
export type TemplateCodes = z.infer<typeof templateCodesSchema>;

/** What the form sends (POST /api/templates, PUT /api/templates/{id}). */
export type TemplateInput = Omit<InvoiceTemplate, "id" | "currency" | "created_at" | "updated_at" | "archived_at">;

export const CURRENCY: Record<InvoiceType, "USD" | "ARS"> = { E: "USD", C: "ARS" };
export const NO_DOCUMENT = 99;
export const CONSUMIDOR_FINAL = 5;

const MAX_POINT_OF_SALE = 99998;
const MAX_PAYMENT_DAYS = 365;
const AMOUNT = /^\d{1,10}([.,]\d{1,2})?$/;

const required = (message: string) => z.string().trim().min(1, message);

/**
 * The form, as the inputs hold it (strings). The same rules as the backend's
 * (services/templates.py), so most mistakes show inline before saving; the
 * backend still checks everything (CUIT check digit included).
 */
export const templateFormSchema = z
  .object({
    name: required("Poné un nombre.").max(80, "Hasta 80 caracteres."),
    invoice_type: invoiceTypeSchema,
    point_of_sale: z
      .string()
      .trim()
      .regex(/^\d+$/, "Un número entero.")
      .refine((value) => Number(value) >= 1 && Number(value) <= MAX_POINT_OF_SALE, "Entre 1 y 99998."),
    client_name: required("Poné el nombre del cliente.").max(200, "Hasta 200 caracteres."),
    client_address: z.string().trim().max(300, "Hasta 300 caracteres."),
    client_country: z.string(),
    client_tax_id: z.string().trim().max(50, "Hasta 50 caracteres."),
    language: z.string(),
    doc_type: z.string(),
    doc_number: z.string().trim().max(20, "Hasta 20 caracteres."),
    iva_condition: z.string(),
    description: required("Describí lo que facturás.").max(1000, "Hasta 1000 caracteres."),
    amount: z
      .string()
      .trim()
      .refine((value) => value === "" || (AMOUNT.test(value) && Number(value.replace(",", ".")) > 0), "Un monto mayor a 0, con hasta 2 decimales."),
    payment_days: z
      .string()
      .trim()
      .regex(/^\d+$/, "Un número entero de días.")
      .refine((value) => Number(value) <= MAX_PAYMENT_DAYS, "Hasta 365 días."),
    service_period: servicePeriodSchema,
  })
  .superRefine((form, ctx) => {
    const missing = (path: keyof typeof form, message: string) => {
      if (!form[path]) ctx.addIssue({ code: "custom", path: [path], message });
    };
    if (form.invoice_type === "E") {
      missing("client_address", "La factura E necesita el domicilio del cliente.");
      missing("client_country", "Elegí el país del cliente.");
      missing("client_tax_id", "Poné su identificación fiscal en su país.");
      missing("language", "Elegí el idioma.");
      return;
    }
    missing("doc_type", "Elegí el tipo de documento.");
    missing("iva_condition", "Elegí la condición frente al IVA.");
    const noDocument = Number(form.doc_type) === NO_DOCUMENT;
    if (form.doc_type && !noDocument) missing("doc_number", "Poné el número de documento.");
    if (noDocument && form.iva_condition && Number(form.iva_condition) !== CONSUMIDOR_FINAL) {
      ctx.addIssue({ code: "custom", path: ["iva_condition"], message: "Sin documento solo puede ser consumidor final." });
    }
  });

export type TemplateFormData = z.infer<typeof templateFormSchema>;

export const EMPTY_TEMPLATE_FORM: TemplateFormData = {
  name: "",
  invoice_type: "E",
  point_of_sale: "",
  client_name: "",
  client_address: "",
  client_country: "",
  client_tax_id: "",
  language: "",
  doc_type: "",
  doc_number: "",
  iva_condition: "",
  description: "",
  amount: "",
  payment_days: "0",
  service_period: "previous_month",
};

const text = (value: string | null) => value ?? "";
const code = (value: number | null) => (value === null ? "" : String(value));

export function templateToForm(template: InvoiceTemplate): TemplateFormData {
  return {
    name: template.name,
    invoice_type: template.invoice_type,
    point_of_sale: String(template.point_of_sale),
    client_name: template.client_name,
    client_address: text(template.client_address),
    client_country: code(template.client_country),
    client_tax_id: text(template.client_tax_id),
    language: code(template.language),
    doc_type: code(template.doc_type),
    doc_number: text(template.doc_number),
    iva_condition: code(template.iva_condition),
    description: template.description,
    amount: text(template.amount),
    payment_days: String(template.payment_days),
    service_period: template.service_period,
  };
}

/**
 * A new template from an existing one: the same invoice (type, punto de
 * venta, description, amount, terms) for another client. Who the client is
 * (name, address, document or tax ID) starts empty, so a copy can't be saved
 * still pointing at the original client; the kind of client (document type,
 * IVA condition, country, language) is kept.
 */
export function copyToForm(template: InvoiceTemplate): TemplateFormData {
  return {
    ...templateToForm(template),
    name: `${template.name} (copia)`.slice(0, 80),
    client_name: "",
    client_address: "",
    client_tax_id: "",
    doc_number: "",
  };
}

/** Only the chosen type's client fields are sent; the others go as null. */
export function formToInput(form: TemplateFormData): TemplateInput {
  const isE = form.invoice_type === "E";
  const optionalText = (value: string) => value.trim() || null;
  const optionalCode = (value: string) => (value ? Number(value) : null);
  const noDocument = Number(form.doc_type) === NO_DOCUMENT;
  return {
    name: form.name.trim(),
    invoice_type: form.invoice_type,
    point_of_sale: Number(form.point_of_sale),
    client_name: form.client_name.trim(),
    client_address: optionalText(form.client_address),
    client_country: isE ? optionalCode(form.client_country) : null,
    client_tax_id: isE ? optionalText(form.client_tax_id) : null,
    language: isE ? optionalCode(form.language) : null,
    doc_type: isE ? null : optionalCode(form.doc_type),
    doc_number: isE || noDocument ? null : optionalText(form.doc_number),
    iva_condition: isE ? null : optionalCode(form.iva_condition),
    description: form.description.trim(),
    amount: form.amount.trim() ? form.amount.trim().replace(",", ".") : null,
    payment_days: Number(form.payment_days),
    service_period: form.service_period,
  };
}

export const SERVICE_PERIOD_LABELS: Record<ServicePeriod, string> = {
  previous_month: "El mes anterior",
  current_month: "El mes en curso",
};
