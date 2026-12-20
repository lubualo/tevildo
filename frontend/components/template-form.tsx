"use client";

import { Controller, useForm, useWatch, type UseFormReturn } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ErrorAlert } from "@/components/error-alert";
import { Panel } from "@/components/page";
import { NETWORK_ERROR, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import {
  CURRENCY,
  NO_DOCUMENT,
  SERVICE_PERIOD_LABELS,
  formToInput,
  templateCodesSchema,
  templateFormSchema,
  templateSchema,
  type InvoiceTemplate,
  type InvoiceType,
  type ServicePeriod,
  type TemplateCodes,
  type TemplateFormData,
} from "@/lib/schemas/templates";

const CODES_FAILED = "No se pudieron cargar las listas de ARCA (países, documentos)";

/** ARCA's code lists the form offers. */
export async function requestTemplateCodes(): Promise<{ codes: TemplateCodes | null; error: string | null }> {
  const result = await loadJson<unknown>("/api/templates/codes", CODES_FAILED);
  if (result.error) return { codes: null, error: result.error };
  const parsed = templateCodesSchema.safeParse(result.data);
  return parsed.success ? { codes: parsed.data, error: null } : { codes: null, error: CODES_FAILED };
}

/** Save a template (create without `id`); returns the saved one or an error message. */
export async function saveTemplate(
  data: TemplateFormData,
  id?: string,
): Promise<{ template: InvoiceTemplate | null; error: string | null }> {
  const failed = "No se pudo guardar la plantilla";
  try {
    const response = await apiFetch(id ? `/api/templates/${id}` : "/api/templates", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(formToInput(data)),
    });
    if (!response.ok) return { template: null, error: await apiErrorMessage(response, failed) };
    const parsed = templateSchema.safeParse(await response.json());
    return parsed.success ? { template: parsed.data, error: null } : { template: null, error: failed };
  } catch {
    return { template: null, error: NETWORK_ERROR };
  }
}

type Form = UseFormReturn<TemplateFormData>;
type FieldName = keyof TemplateFormData;

const TYPE_HELP: Record<InvoiceType, string> = {
  E: "Exportación de servicios, a un cliente del exterior. En dólares.",
  C: "A un cliente en Argentina. En pesos.",
};

// ARCA calls 99 "Doc. (Otro)": with number 0 it is a consumidor final without a document
const docTypeLabel = (id: number, name: string) => (id === NO_DOCUMENT ? "Sin documento (consumidor final)" : name);

function FieldError({ form, name }: { form: Form; name: FieldName }) {
  const message = form.formState.errors[name]?.message;
  return message ? (
    <p id={`${name}-error`} className="mt-1 text-sm text-destructive">
      {message}
    </p>
  ) : null;
}

/** Label, input and its error, with the error announced for the input. */
function Field({
  form,
  name,
  label,
  help,
  className,
  children,
}: {
  form: Form;
  name: FieldName;
  label: string;
  help?: string;
  className?: string;
  children: (describedBy: string | undefined, invalid: boolean) => React.ReactNode;
}) {
  const invalid = Boolean(form.formState.errors[name]);
  const describedBy = [help && `${name}-help`, invalid && `${name}-error`].filter(Boolean).join(" ") || undefined;
  return (
    <div className={className}>
      <Label htmlFor={name}>{label}</Label>
      {help && (
        <p id={`${name}-help`} className="text-sm text-muted-foreground">
          {help}
        </p>
      )}
      <div className="mt-1.5">{children(describedBy, invalid)}</div>
      <FieldError form={form} name={name} />
    </div>
  );
}

function CodeSelect({
  form,
  name,
  codes,
  placeholder,
  describedBy,
  invalid,
  label = (_id: number, text: string) => text,
}: {
  form: Form;
  name: FieldName;
  codes: { id: number; name: string }[];
  placeholder: string;
  describedBy?: string;
  invalid: boolean;
  label?: (id: number, name: string) => string;
}) {
  return (
    <Controller
      control={form.control}
      name={name}
      render={({ field }) => (
        <Select value={field.value} onValueChange={field.onChange}>
          <SelectTrigger id={name} aria-describedby={describedBy} aria-invalid={invalid} className="w-full">
            <SelectValue placeholder={placeholder} />
          </SelectTrigger>
          <SelectContent className="max-h-72">
            {codes.map((code) => (
              <SelectItem key={code.id} value={String(code.id)}>
                {label(code.id, code.name)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
    />
  );
}

function ExportClient({ form, codes }: { form: Form; codes: TemplateCodes }) {
  return (
    <>
      <Field form={form} name="client_country" label="País" className="sm:col-span-1">
        {(describedBy, invalid) => (
          <CodeSelect form={form} name="client_country" codes={codes.countries} placeholder="Elegí el país" describedBy={describedBy} invalid={invalid} />
        )}
      </Field>
      <Field form={form} name="client_tax_id" label="Identificación fiscal" help="La de su país (EIN, VAT, NIF…)." className="sm:col-span-1">
        {(describedBy, invalid) => (
          <Input id="client_tax_id" aria-describedby={describedBy} aria-invalid={invalid} {...form.register("client_tax_id")} />
        )}
      </Field>
      <Field form={form} name="language" label="Idioma de la factura" className="sm:col-span-1">
        {(describedBy, invalid) => (
          <CodeSelect form={form} name="language" codes={codes.languages} placeholder="Elegí el idioma" describedBy={describedBy} invalid={invalid} />
        )}
      </Field>
    </>
  );
}

function DomesticClient({ form, codes }: { form: Form; codes: TemplateCodes }) {
  const noDocument = Number(useWatch({ control: form.control, name: "doc_type" })) === NO_DOCUMENT;
  return (
    <>
      <Field form={form} name="doc_type" label="Documento">
        {(describedBy, invalid) => (
          <CodeSelect form={form} name="doc_type" codes={codes.doc_types} placeholder="Elegí el tipo" label={docTypeLabel} describedBy={describedBy} invalid={invalid} />
        )}
      </Field>
      {!noDocument && (
        <Field form={form} name="doc_number" label="Número de documento">
          {(describedBy, invalid) => (
            <Input id="doc_number" inputMode="numeric" placeholder="20-12345678-9" aria-describedby={describedBy} aria-invalid={invalid} {...form.register("doc_number")} />
          )}
        </Field>
      )}
      <Field form={form} name="iva_condition" label="Condición frente al IVA" className="sm:col-span-2">
        {(describedBy, invalid) => (
          <CodeSelect form={form} name="iva_condition" codes={codes.iva_conditions} placeholder="Elegí la condición" describedBy={describedBy} invalid={invalid} />
        )}
      </Field>
    </>
  );
}

export function TemplateForm({
  initial,
  codes,
  submitLabel,
  saving,
  error,
  onSubmit,
}: {
  initial: TemplateFormData;
  codes: TemplateCodes;
  submitLabel: string;
  saving: boolean;
  error: string | null;
  onSubmit: (data: TemplateFormData) => void;
}) {
  const form = useForm<TemplateFormData>({ resolver: zodResolver(templateFormSchema), defaultValues: initial });
  const invoiceType = useWatch({ control: form.control, name: "invoice_type" });
  const currency = CURRENCY[invoiceType];

  return (
    <form onSubmit={form.handleSubmit(onSubmit)} noValidate className="space-y-4">
      <ErrorAlert message={error} />

      <Panel aria-labelledby="template-title" className="space-y-5">
        <h2 id="template-title" className="text-base font-semibold">
          Plantilla
        </h2>
        <Field form={form} name="name" label="Nombre" help="Para reconocerla al emitir.">
          {(describedBy, invalid) => (
            <Input id="name" placeholder="Acme, mensual" aria-describedby={describedBy} aria-invalid={invalid} {...form.register("name")} />
          )}
        </Field>
        <fieldset>
          <legend className="text-sm font-medium">Tipo de factura</legend>
          <Controller
            control={form.control}
            name="invoice_type"
            render={({ field }) => (
              <ToggleGroup
                type="single"
                value={field.value}
                onValueChange={(value) => value && field.onChange(value)}
                aria-label="Tipo de factura"
                className="mt-1.5"
              >
                <ToggleGroupItem value="E">Factura E</ToggleGroupItem>
                <ToggleGroupItem value="C">Factura C</ToggleGroupItem>
              </ToggleGroup>
            )}
          />
          <p className="mt-1.5 text-sm text-muted-foreground">{TYPE_HELP[invoiceType]}</p>
        </fieldset>
        <Field form={form} name="point_of_sale" label="Punto de venta" help="El de ARCA para este tipo de factura.">
          {(describedBy, invalid) => (
            <Input id="point_of_sale" inputMode="numeric" className="w-28 tabular-nums" aria-describedby={describedBy} aria-invalid={invalid} {...form.register("point_of_sale")} />
          )}
        </Field>
      </Panel>

      <Panel aria-labelledby="client-title" className="space-y-5">
        <h2 id="client-title" className="text-base font-semibold">
          Cliente
        </h2>
        <div className="grid gap-5 sm:grid-cols-2">
          <Field form={form} name="client_name" label="Nombre o razón social" className="sm:col-span-2">
            {(describedBy, invalid) => (
              <Input id="client_name" aria-describedby={describedBy} aria-invalid={invalid} {...form.register("client_name")} />
            )}
          </Field>
          <Field
            form={form}
            name="client_address"
            label="Domicilio"
            help={invoiceType === "C" ? "Opcional." : undefined}
            className="sm:col-span-2"
          >
            {(describedBy, invalid) => (
              <Input id="client_address" aria-describedby={describedBy} aria-invalid={invalid} {...form.register("client_address")} />
            )}
          </Field>
          {invoiceType === "E" ? <ExportClient form={form} codes={codes} /> : <DomesticClient form={form} codes={codes} />}
        </div>
      </Panel>

      <Panel aria-labelledby="billing-title" className="space-y-5">
        <h2 id="billing-title" className="text-base font-semibold">
          Lo que facturás
        </h2>
        <Field form={form} name="description" label="Descripción" help="Aparece como el ítem de la factura.">
          {(describedBy, invalid) => (
            <Textarea id="description" rows={3} aria-describedby={describedBy} aria-invalid={invalid} {...form.register("description")} />
          )}
        </Field>
        <div className="grid gap-5 sm:grid-cols-2">
          <Field
            form={form}
            name="amount"
            label={`Monto (${currency === "USD" ? "US$" : "$"})`}
            help="Opcional: se propone al emitir y lo podés cambiar."
          >
            {(describedBy, invalid) => (
              <Input id="amount" inputMode="decimal" placeholder="4500.00" className="tabular-nums" aria-describedby={describedBy} aria-invalid={invalid} {...form.register("amount")} />
            )}
          </Field>
          <Field form={form} name="payment_days" label="Días para el pago" help="El vencimiento es la fecha de emisión más estos días.">
            {(describedBy, invalid) => (
              <Input id="payment_days" inputMode="numeric" className="w-28 tabular-nums" aria-describedby={describedBy} aria-invalid={invalid} {...form.register("payment_days")} />
            )}
          </Field>
        </div>
        <fieldset>
          <legend className="text-sm font-medium">Período del servicio</legend>
          <p className="text-sm text-muted-foreground">Qué mes cubre la factura, según la fecha en que la emitís.</p>
          <div className="mt-2 flex flex-col gap-2 sm:flex-row sm:gap-6">
            {(Object.entries(SERVICE_PERIOD_LABELS) as [ServicePeriod, string][]).map(([value, label]) => (
              <label key={value} className="flex cursor-pointer items-center gap-2 text-sm">
                <input type="radio" value={value} className="size-4 accent-ink" {...form.register("service_period")} />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
        {invoiceType === "E" && (
          <p className="text-sm text-muted-foreground">
            El tipo de cambio no se guarda en la plantilla: se elige al emitir, porque cambia todos los días.
          </p>
        )}
      </Panel>

      <div className="flex justify-end">
        <Button type="submit" disabled={saving} className="w-full sm:w-auto">
          {saving ? "Guardando…" : submitLabel}
        </Button>
      </div>
    </form>
  );
}
