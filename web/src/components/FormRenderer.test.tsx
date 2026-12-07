import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import type { FieldDef, FieldValues } from "../lib/types";
import { FormRenderer } from "./FormRenderer";

const FIELDS: FieldDef[] = [
  {
    key: "needs",
    label: "What do you need?",
    type: "multiselect",
    required: true,
    options: [
      { value: "db", label: "Database" },
      { value: "dns", label: "DNS" },
    ],
  },
  {
    key: "engine",
    label: "Database engine",
    type: "select",
    options: [{ value: "pg", label: "PostgreSQL" }],
    show_if: { field: "needs", equals: "db" },
  },
  { key: "notes", label: "Notes", type: "textarea", help: "Anything else" },
];

function Harness({ errors }: { errors?: Record<string, string> }) {
  const [values, setValues] = useState<FieldValues>({});
  return (
    <FormRenderer
      fields={FIELDS}
      values={values}
      errors={errors}
      onChange={(k, v) => setValues((old) => ({ ...old, [k]: v }))}
    />
  );
}

describe("FormRenderer", () => {
  it("reveals a conditional field when its condition is met", async () => {
    render(<Harness />);
    expect(screen.queryByLabelText("Database engine")).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Database"));
    expect(screen.getByLabelText("Database engine")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Database"));
    expect(screen.queryByLabelText("Database engine")).not.toBeInTheDocument();
  });

  it("shows field errors in place of help text", () => {
    render(<Harness errors={{ notes: "required" }} />);
    const notes = screen.getByLabelText("Notes");
    expect(notes).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText("required")).toBeInTheDocument();
    expect(screen.queryByText("Anything else")).not.toBeInTheDocument();
  });
});
