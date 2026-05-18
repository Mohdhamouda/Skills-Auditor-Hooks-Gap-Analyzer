---
name: pdf-form-filling
description: Use this skill whenever the user wants to fill out a PDF form, extract form fields from a PDF, or batch-process PDF forms with structured data. Trigger this even if the user just mentions a .pdf file and form fields, or asks to populate a template, fill in fields, or generate filled PDFs from a spreadsheet — even if they don't explicitly say "form filling".
license: Apache-2.0
metadata:
  author: hackathon-team-alpha
  version: "1.1"
---

# PDF Form Filling

## When to use this skill

Use this skill when the user asks to:
- Fill a PDF form from a JSON / CSV / Excel source
- Extract the set of fillable fields from a PDF
- Batch-process the same form across many records

## Procedure (plan-validate-execute)

1. Extract form fields: `python scripts/analyze_form.py input.pdf` → `form_fields.json`
2. Build `field_values.json` mapping each field to its value
3. Validate: `python scripts/validate_fields.py form_fields.json field_values.json`
4. If validation fails, revise and re-validate before filling
5. Fill: `python scripts/fill_form.py input.pdf field_values.json output.pdf`

## Gotchas

- Adobe-Acrobat-created forms expose field names; LibreOffice-created forms often do not — fall back to coordinate-based filling for the latter.
- Checkbox values are `/Yes` or `/Off`, never `true`/`false`.
- Date fields use `D:YYYYMMDDHHmmSS` format; passing ISO 8601 silently fails.

## Output template

```
{
  "filled": "<path to output.pdf>",
  "fields_filled": <int>,
  "fields_skipped": <int>,
  "warnings": [<list of warnings>]
}
```

## Validation loop

After filling, run `python scripts/verify_output.py output.pdf` and confirm the
returned `fields_filled` matches the count in `field_values.json`. If not,
treat as a destructive failure and roll back.
