import { readFileSync } from "node:fs";

const report = JSON.parse(readFileSync(process.argv[2], "utf8"));
function count(suite) {
  return (suite.specs ?? []).reduce((total, spec) => total + spec.tests.length, 0)
    + (suite.suites ?? []).reduce((total, child) => total + count(child), 0);
}
const total = count(report);
if (!total) throw new Error("No browser tests discovered");
console.log(total);
