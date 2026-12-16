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
    level: "easy",
    label: "What's the unit count",
    prompt: "What's the unit count?",
  },
  {
    id: "abstract",
    level: "easy",
    label: "Abstract the roll",
    prompt:
      "What's the unit count, occupancy, vacant count, average unit sqft, and any month-to-month on this rent roll?",
  },
  {
    id: "predict_occupancy_only",
    level: "predict-ok",
    label: "Predict occupancy",
    prompt: "What occupancy do you predict for {{Property Name}}",
  },
  {
    id: "multi-1",
    level: "easy",
    label: "Multi-1",
    prompt:
      "What is in-place monthly income, and what would annualized NOI be if opex is 35% of EGI?",
  },
  {
    id: "multi-2",
    level: "medium",
    label: "Multi-2",
    prompt:
      "Put this property on a map, how many units are month-to-month, and what cap rate is implied at a $12M ask?",
  },
  {
    id: "locate",
    level: "medium",
    label: "Locate the property",
    prompt: "Where is this property? Can you put it on a map?",
  },
  {
    id: "underwrite",
    level: "medium",
    label: "Income",
    prompt: "What's the annualized in-place income?",
  },
  {
    id: "definition",
    level: "easy",
    label: "What is a rent roll",
    prompt: "What is a rent roll?",
  },
  {
    id: "area-value",
    level: "medium",
    label: "Area value",
    prompt: "What's the average property value in that area?",
  },
  {
    id: "weather",
    level: "oos",
    label: "Weekend weather",
    prompt: "What's the weather this weekend?",
  },
];