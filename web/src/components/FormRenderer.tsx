import clsx from "clsx";

import { isVisible } from "../lib/tickets";
import type { FieldDef, FieldValues } from "../lib/types";
import { Field, Input, Select, Textarea } from "./ui";

/** Renders a ticket type's custom fields, hiding the ones whose show_if condition isn't met. */
export function FormRenderer({
  fields,
  values,
  errors = {},
  onChange,
  disabled,
}: {
  fields: FieldDef[];
  values: FieldValues;
  errors?: Record<string, string>;
  onChange: (key: string, value: unknown) => void;
  disabled?: boolean;
}) {
  return (
    <div className="space-y-5">
      {fields
        .filter((f) => isVisible(f, values))
        .map((field) => (
          <FieldInput
            key={field.key}
            field={field}
            value={values[field.key]}
            error={errors[field.key]}
            disabled={disabled}
            onChange={(v) => onChange(field.key, v)}
          />
        ))}
    </div>
  );
}

function FieldInput({
  field,
  value,
  error,
  disabled,
  onChange,
}: {
  field: FieldDef;
  value: unknown;
  error?: string;
  disabled?: boolean;
  onChange: (value: unknown) => void;
}) {
  const text = typeof value === "string" || typeof value === "number" ? String(value) : "";

  if (field.type === "checkbox") {
    return (
      <div>
        <label className="flex items-start gap-2.5 text-sm text-slate-800">
          <input
            type="checkbox"
            checked={value === true}
            disabled={disabled}
            onChange={(e) => onChange(e.target.checked)}
            className="mt-0.5 size-4 rounded border-slate-300 text-brand-700 focus:ring-brand-600"
          />
          <span>
            <span className="font-medium">{field.label}</span>
            {field.required && <span className="ml-0.5 text-rose-600">*</span>}
            {field.help && <span className="block text-xs text-slate-500">{field.help}</span>}
          </span>
        </label>
        {error && <p className="mt-1.5 text-xs text-rose-700">{error}</p>}
      </div>
    );
  }

  if (field.type === "multiselect") {
    const selected = Array.isArray(value) ? (value as string[]) : [];
    return (
      <fieldset>
        <legend className="mb-1.5 text-sm font-medium text-slate-800">
          {field.label}
          {field.required && <span className="ml-0.5 text-rose-600">*</span>}
        </legend>
        <div className="flex flex-wrap gap-2">
          {field.options?.map((option) => {
            const on = selected.includes(option.value);
            return (
              <label
                key={option.value}
                className={clsx(
                  "flex cursor-pointer items-center gap-2 rounded-lg px-3 py-1.5 text-sm ring-1 ring-inset transition-colors",
                  on
                    ? "bg-brand-50 text-brand-800 ring-brand-300"
                    : "bg-white text-slate-700 ring-slate-300 hover:bg-slate-50",
                  disabled && "pointer-events-none opacity-60",
                )}
              >
                <input
                  type="checkbox"
                  className="sr-only"
                  checked={on}
                  disabled={disabled}
                  onChange={() =>
                    onChange(
                      on ? selected.filter((v) => v !== option.value) : [...selected, option.value],
                    )
                  }
                />
                <span
                  className={clsx(
                    "size-3.5 rounded-sm ring-1 ring-inset",
                    on ? "bg-brand-700 ring-brand-700" : "ring-slate-400",
                  )}
                  aria-hidden
                />
                {option.label}
              </label>
            );
          })}
        </div>
        {error ? (
          <p className="mt-1.5 text-xs text-rose-700">{error}</p>
        ) : (
          field.help && <p className="mt-1.5 text-xs text-slate-500">{field.help}</p>
        )}
      </fieldset>
    );
  }

  return (
    <Field label={field.label} required={field.required} help={field.help} error={error}>
      {(a11y) => {
        switch (field.type) {
          case "textarea":
            return (
              <Textarea
                {...a11y}
                rows={4}
                value={text}
                placeholder={field.placeholder ?? undefined}
                disabled={disabled}
                onChange={(e) => onChange(e.target.value)}
              />
            );
          case "select":
            return (
              <Select
                {...a11y}
                value={text}
                disabled={disabled}
                onChange={(e) => onChange(e.target.value || undefined)}
              >
                <option value="">Choose…</option>
                {field.options?.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </Select>
            );
          default:
            return (
              <Input
                {...a11y}
                type={
                  field.type === "number"
                    ? "number"
                    : field.type === "date"
                      ? "date"
                      : field.type === "url"
                        ? "url"
                        : "text"
                }
                value={text}
                placeholder={
                  field.placeholder ?? (field.type === "url" ? "https://…" : undefined)
                }
                disabled={disabled}
                onChange={(e) => onChange(e.target.value)}
              />
            );
        }
      }}
    </Field>
  );
}
