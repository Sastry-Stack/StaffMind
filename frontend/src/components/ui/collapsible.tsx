import * as CollapsiblePrimitive from "@radix-ui/react-collapsible";

// The Radix collapsible, wrapped the way every other primitive here is.
//
// The dependency was already installed and had no importer. Adding this file
// rather than a fourth hand-rolled `useState` + chevron (SupportingDocuments,
// TimeRangePicker, RecordChangeList each grew their own) keeps one canonical
// disclosure, per CLAUDE.md rule 12 — and the trigger/content pairing wires
// `aria-expanded` and `aria-controls` for free, which matters more than usual
// on the sign-in surface this was added for.

const Collapsible = CollapsiblePrimitive.Root;

const CollapsibleTrigger = CollapsiblePrimitive.CollapsibleTrigger;

const CollapsibleContent = CollapsiblePrimitive.CollapsibleContent;

export { Collapsible, CollapsibleTrigger, CollapsibleContent };
