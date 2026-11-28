// Experiment: gas of storing the full evidence record on chain vs PharmaChain's hybrid hash.
// Run:  npx hardhat run scripts/measure_storage.js        (in-process Hardhat network, nothing to start)
const fs = require("fs");
const path = require("path");
const hre = require("hardhat");

const N = 500; // events replayed (real rows from data/events.csv, in batch order)

function readEvents(file, n) {
  const lines = fs.readFileSync(file, "utf8").trim().split(/\r?\n/);
  const head = lines[0].split(",");
  return lines.slice(1, n + 1).map((l) => Object.fromEntries(l.split(",").map((v, i) => [head[i], v])));
}
const B = (v) => v === "True";
const median = (a) => { const s = [...a].sort((x, y) => x - y); return s[Math.floor(s.length / 2)]; };

async function main() {
  const evs = readEvents(path.join(__dirname, "..", "data", "events.csv"), N);
  const store = await hre.ethers.deployContract("EvidenceStore");
  await store.waitForDeployment();
  const full = [], hybrid = [];
  for (const e of evs) {
    const rec = {
      batchId: e.batch_key, leg: Number(e.leg), step: Number(e.step), actor: e.actor, timestamp: BigInt(e.ts),
      tempX100: Math.round(Number(e.temperature) * 100), humidityX10: Math.round(Number(e.humidity) * 10),
      gpsLatE6: BigInt(Math.round(Number(e.gps_lat) * 1e6)), gpsLngE6: BigInt(Math.round(Number(e.gps_lng) * 1e6)),
      weightGrams: Math.round(Number(e.weight) * 1000), doorOpen: B(e.door_open), battery: Number(e.battery_level),
      qrVerified: B(e.qr_verified), rfidScanned: B(e.rfid_scanned), sealIntact: B(e.seal_intact),
      duplicateSerial: B(e.duplicate_serial), sensorId: e.sensor_id,
    };
    full.push(Number((await (await store.storeFull(rec)).wait()).gasUsed));
    hybrid.push(Number((await (await store.foldHash(e.batch_key, e.evidence_hash)).wait()).gasUsed));
  }
  const out = {
    events: evs.length,
    full_record_median_gas: median(full),
    hybrid_hash_median_gas: median(hybrid),
    extra_gas_per_event: median(full) - median(hybrid),
    storage_slots_full: 6, // see EvidenceStore.FullRecord layout
  };
  console.table(out);
  fs.writeFileSync(path.join(__dirname, "..", "results", "storage_comparison.json"), JSON.stringify(out, null, 2));
}
main().catch((e) => { console.error(e); process.exitCode = 1; });
