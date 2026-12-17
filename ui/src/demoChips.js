export function fillChipPrompt(prompt, vault) {
  const raw = String(prompt || "");
  // Occupancy-only chip: leave {{Property Name}} for the user to complete.
  if (raw.includes("{{Property Name}}")) {
    return raw;
  }
  const name = vault?.property_name || "this property";
  const asOf = vault?.as_of || "the roll as-of";
  return raw.replaceAll("{property_name}", name).replaceAll("{as_of}", asOf);
}

export const DEMO_CHIPS = [
  {
    id: "unit-count",
    line: 1,
    level: "easy",
    label: "Planless",
    prompt: "What's the unit count?",
  },
  {
    id: "with-plan",
    line: 1,
    level: "easy",
    label: "With Plan",
    prompt:
      "Give me the average unit size, the in-place monthly income, NOI with $400,000 of annual operating expenses, and the implied cap rate at a $12,000,000 ask.",
  },
  {
    id: "predict_occupancy_only",
    line: 1,
    level: "predict-ok",
    label: "Predict occupancy",
    prompt: "What occupancy do you predict for {{Property Name}}",
  },
  {
    id: "weather",
    line: 1,
    level: "oos",
    label: "Out of scope",
    prompt: "What's the weather this weekend?",
  },
  {
    id: "abstract",
    line: 2,
    level: "easy",
    label: "Abstract the roll",
    prompt:
      "What's the unit count, occupancy, vacant count, average unit sqft, and any month-to-month on this rent roll?",
  },
  {
    id: "multi-1",
    line: 2,
    level: "easy",
    label: "Multi-1",
    prompt:
      "What is in-place monthly income, and what would annualized NOI be if opex is 35% of EGI?",
  },
  {
    id: "multi-2",
    line: 2,
    level: "medium",
    label: "Multi-2",
    prompt:
      "Put this property on a map, how many units are month-to-month, and what cap rate is implied at a $12M ask?",
  },
  {
    id: "locate",
    line: 2,
    level: "medium",
    label: "Locate the property",
    prompt: "Where is this property? Can you put it on a map?",
  },
  {
    id: "underwrite",
    line: 2,
    level: "medium",
    label: "Income",
    prompt: "What's the annualized in-place income?",
  },
  {
    id: "definition",
    line: 2,
    level: "easy",
    label: "What is a rent roll",
    prompt: "What is a rent roll?",
  },
  {
    id: "area-value",
    line: 2,
    level: "medium",
    label: "Area value",
    prompt: "What's the average property value in that area?",
  },
];