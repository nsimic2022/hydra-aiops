// The AI timeline helpers: friendly tool names, the sources a piece of work used, the live pill text.
import { test } from "node:test";
import assert from "node:assert/strict";
import { toolWord, workSources, workLabel, attachWork } from "../src/lib/aiwork.js";

test("tool names are short and known tools map to their source", () => {
  assert.equal(toolWord("zabbix_request"), "ZABBIX");
  assert.equal(toolWord("hydra_clickhouse_query"), "LOGS");
  assert.equal(toolWord("netbox_request"), "NETBOX");
  assert.equal(toolWord("kubectl_describe"), "KUBERNETES");
  assert.equal(toolWord("fetch_skill"), "SKILL");
  assert.equal(toolWord("something_else"), "SOMETHING_ELSE");
});

test("sources: tools first, then what Hydra added, each once", () => {
  const steps = [{ kind: "tool", tool: "zabbix_request" }, { kind: "think" }, { kind: "tool", tool: "zabbix_request" },
    { kind: "tool", tool: "hydra_clickhouse_query" }];
  const stages = [{ name: "alert" }, { name: "history" }, { name: "inventory" }];
  assert.deepEqual(workSources(steps, stages).map((s) => s.label), ["ZABBIX", "LOGS", "HISTORY", "INVENTORY"]);
  assert.deepEqual(workSources([], []), []);
});

test("the live pill says what the AI does now", () => {
  assert.equal(workLabel({ ai_phase: "tools", ai_tool: "zabbix_request", ai_step: 2, ai_max: 3, ai_secs: 80 }),
    "Reading Zabbix… · step 2 of at most 3 · 1 min 20 s");
  assert.match(workLabel({ ai_phase: "thinking", ai_step: 1, ai_max: 15, ai_secs: 5 }), /^Thinking… · step 1 of at most 15/);
});

test("attachWork puts the work on the AI answer, not on the question", () => {
  const chat = { rev: 0, messages: [{ kind: "auto", text: "q" }, { kind: "ai", text: "answer" }] };
  attachWork(chat, { steps: [{ kind: "tool", tool: "zabbix_request" }], stages: [{ name: "alert" }], secs: 9, model: "m" });
  assert.equal(chat.messages[1].steps.length, 1);
  assert.equal(chat.messages[1].secs, 9);
  assert.equal(chat.messages[0].steps, undefined);
  attachWork(chat, { error: "x" });
  assert.equal(chat.rev, 1);
});
