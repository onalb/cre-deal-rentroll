import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DEMO_CHIPS, fillChipPrompt } from "./demoChips.js";

const ids = DEMO_CHIPS.map((c) => c.id);
assert.deepEqual(ids, [
  "unit-count",
  "abstract",
  "predict_occupancy_only",
  "multi-1",
  "multi-2",
  "locate",
  "underwrite",
  "definition",
  "area-value",
  "weather",
]);

const unitCount = DEMO_CHIPS.find((c) => c.id === "unit-count");
assert.equal(DEMO_CHIPS[0], unitCount);
assert.equal(unitCount.label, "What's the unit count");
assert.equal(unitCount.level, "easy");
assert.equal(unitCount.prompt, "What's the unit count?");
assert.equal(`chip-${unitCount.level}`, "chip-easy");

const abstract = DEMO_CHIPS.find((c) => c.id === "abstract");
assert.equal(abstract.label, "Abstract the roll");
assert.match(abstract.prompt, /unit count/i);
assert.match(abstract.prompt, /occupancy/i);
assert.match(abstract.prompt, /vacant/i);
assert.doesNotMatch(abstract.prompt, /in-place|income/i);
assert.match(abstract.prompt, /average unit sqft/i);
assert.match(abstract.prompt, /month-to-month/i);
assert.doesNotMatch(abstract.prompt, /short bullet/i);
assert.doesNotMatch(abstract.prompt, /not one paragraph/i);
assert.equal("searchFail" in abstract, false);

const agentsPy = readFileSync(
  new URL("../../api/cre_rentroll/agents.py", import.meta.url),
  "utf8",
);
const abstractSkill = readFileSync(
  new URL("../../../capabilities-gateway/skills/rent-roll-abstract/SKILL.md", import.meta.url),
  "utf8",
);
const citationSkill = readFileSync(
  new URL("../../../capabilities-gateway/skills/citation-policy/SKILL.md", import.meta.url),
  "utf8",
);
assert.match(agentsPy, /short bullet per asked item/);
assert.match(abstractSkill, /short bullet per asked item/);
assert.match(citationSkill, /short bullet per asked item/);

const multi1 = DEMO_CHIPS.find((c) => c.id === "multi-1");
assert.equal(multi1.label, "Multi-1");
assert.equal(multi1.level, "easy");
assert.match(multi1.prompt, /in-place monthly income/i);
assert.match(multi1.prompt, /NOI/i);

const multi2 = DEMO_CHIPS.find((c) => c.id === "multi-2");
assert.equal(multi2.label, "Multi-2");
assert.equal(multi2.level, "medium");
assert.match(multi2.prompt, /map/i);
assert.match(multi2.prompt, /\$12M/);

const income = DEMO_CHIPS.find((c) => c.id === "underwrite");
assert.equal(income.label, "Income");
assert.match(income.prompt, /annualized in-place income/i);

const definition = DEMO_CHIPS.find((c) => c.id === "definition");
assert.equal(definition.label, "What is a rent roll");
assert.equal(definition.level, "easy");
assert.equal(definition.prompt, "What is a rent roll?");
assert.doesNotMatch(definition.prompt, /occupancy|income|map|cap rate/i);

const areaValue = DEMO_CHIPS.find((c) => c.id === "area-value");
assert.equal(areaValue.label, "Area value");
assert.equal(areaValue.level, "medium");
assert.equal(areaValue.prompt, "What's the average property value in that area?");

const predictOnly = DEMO_CHIPS.find((c) => c.id === "predict_occupancy_only");
assert.equal(predictOnly.label, "Predict occupancy");
assert.equal(predictOnly.level, "predict-ok");
assert.equal(
  predictOnly.prompt,
  "What occupancy do you predict for {{Property Name}}",
);
assert.doesNotMatch(predictOnly.prompt, /as of/i);
assert.doesNotMatch(predictOnly.prompt, /\{property_name\}|\{as_of\}/);
assert.doesNotMatch(predictOnly.prompt, /expir|MTM|income at risk|loss-to-lease/i);
assert.equal(
  fillChipPrompt(predictOnly.prompt, { property_name: "La Cordoba", as_of: "2024-06-01" }),
  "What occupancy do you predict for {{Property Name}}",
);
assert.equal("searchFail" in predictOnly, false);

const css = readFileSync(new URL("./styles.css", import.meta.url), "utf8");
assert.match(css, /button\.chip-easy\s*\{\s*--chip:\s*#2f6b4f\s*;/);
assert.match(css, /button\.chip-medium\s*\{\s*--chip:\s*#c4921a\s*;/);
assert.match(css, /button\.chip-predict-ok\s*\{\s*--chip:\s*#2f6b4f\s*;/);
assert.equal(`chip-${definition.level}`, "chip-easy");
assert.equal(`chip-${multi1.level}`, "chip-easy");
assert.equal(`chip-${multi2.level}`, "chip-medium");
assert.equal(`chip-${predictOnly.level}`, "chip-predict-ok");