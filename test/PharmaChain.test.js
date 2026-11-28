const { expect } = require("chai");
const { ethers } = require("hardhat");

const id = (s) => ethers.id(s); // keccak256 of a string -> bytes32
const ET = { Manufacturer: 1, QualityLab: 2, PackagingCenter: 3, Warehouse: 4, Logistics: 5, Distributor: 6, Pharmacy: 7, Hospital: 8 };
const FAR_FUTURE = 4102444800n; // 2100-01-01
const T0 = 1735689600n;         // 2025-01-01

describe("PharmaChain", function () {
  let pc, regulator, gateway, outsider, actors;

  beforeEach(async function () {
    [regulator, gateway, outsider] = await ethers.getSigners();
    pc = await ethers.deployContract("PharmaChain", [regulator.address, gateway.address]);

    // one fake address per entity type (entities never sign; the gateway submits)
    actors = {};
    for (const [name, t] of Object.entries(ET)) {
      actors[name] = ethers.getAddress(ethers.dataSlice(id("entity:" + name), 12));
      await pc.registerEntity(actors[name], t, 1, true, FAR_FUTURE, false);
    }
    await pc.addMedicine(id("MED_A"), 20, 80); // 2.0 .. 8.0 C
    await pc.connect(gateway).mintBatch(id("B1"), id("MED_A"), actors.Manufacturer, id("SN-1"), FAR_FUTURE);
  });

  // helper: build an EventInput, good by default
  const ev = (over = {}) => ({
    batchId: id("B1"), leg: 0, step: 0, actor: actors.Manufacturer, timestamp: T0,
    tempX10: 50, qrVerified: true, sealIntact: true, duplicateSerial: false, gpsPresent: true,
    evidenceHash: id("evidence"), ...over,
  });
  const stepActors = () => [actors.Manufacturer, actors.QualityLab, actors.PackagingCenter, actors.Warehouse,
                            actors.Logistics, actors.Distributor, actors.Pharmacy, actors.Pharmacy];

  it("records a full clean leg with no violations", async function () {
    const a = stepActors();
    for (let s = 0; s < 8; s++) {
      await expect(pc.connect(gateway).recordEvent(ev({ step: s, actor: a[s] }))).to.not.emit(pc, "RuleViolation");
    }
    const [exists, count, viol] = await pc.verifyBatch(id("B1"));
    expect(exists).to.equal(true);
    expect(count).to.equal(8n);
    expect(viol).to.equal(0n);
  });

  it("flags QR, seal, temperature and duplicate serial in one bitmask", async function () {
    await expect(pc.connect(gateway).recordEvent(ev({ qrVerified: false, sealIntact: false, tempX10: 150, duplicateSerial: true })))
      .to.emit(pc, "RuleViolation").withArgs(id("B1"), 0, 0, 1 | 2 | 4 | 8);
  });

  it("raises a soft LicenceAlert for an expired licence, without a violation flag", async function () {
    await pc.registerEntity(actors.Manufacturer, ET.Manufacturer, 1, true, T0 - 1n, false);
    const tx = pc.connect(gateway).recordEvent(ev());
    await expect(tx).to.emit(pc, "LicenceAlert").withArgs(id("B1"), 0, 0, actors.Manufacturer);
    await expect(tx).to.not.emit(pc, "RuleViolation");
    expect((await pc.verifyBatch(id("B1"))).violationCount).to.equal(0);
  });

  it("rejects any event after the batch's expiry date (expired medicine)", async function () {
    await pc.connect(gateway).mintBatch(id("OLD"), id("MED_A"), actors.Manufacturer, id("SN-OLD"), T0 - 1n);
    await expect(pc.connect(gateway).recordEvent(ev({ batchId: id("OLD") }))).to.be.revertedWith("batch expired");
    // an event on or before the expiry date is still accepted
    await pc.connect(gateway).mintBatch(id("OK"), id("MED_A"), actors.Manufacturer, id("SN-OK"), T0);
    await expect(pc.connect(gateway).recordEvent(ev({ batchId: id("OK") }))).to.not.be.reverted;
  });

  it("respects the temperature tolerance", async function () {
    await pc.setTempTolerance(10); // 1.0 C
    await expect(pc.connect(gateway).recordEvent(ev({ tempX10: 89 }))).to.not.emit(pc, "RuleViolation");
  });

  it("flags QR and temperature only when the batch count reaches the threshold", async function () {
    await pc.setThresholds(3, 2); // QR: 3 failures, temperature: 2 excursions
    const a = stepActors();
    const bad = (s) => ev({ step: s, actor: a[s], qrVerified: false, tempX10: 150 });
    await expect(pc.connect(gateway).recordEvent(bad(0))).to.not.emit(pc, "RuleViolation");            // qr 1, temp 1
    await expect(pc.connect(gateway).recordEvent(bad(1))).to.emit(pc, "RuleViolation").withArgs(id("B1"), 0, 1, 4);     // temp 2
    await expect(pc.connect(gateway).recordEvent(bad(2))).to.emit(pc, "RuleViolation").withArgs(id("B1"), 0, 2, 1 | 4); // qr 3
  });

  it("GPS-gap rule (experiment 5): off by default, flags at the threshold when on", async function () {
    const a = stepActors();
    const gap = (s) => ev({ step: s, actor: a[s], gpsPresent: false });
    await expect(pc.connect(gateway).recordEvent(gap(0))).to.not.emit(pc, "RuleViolation");             // off: gap 1
    await expect(pc.connect(gateway).recordEvent(gap(1))).to.not.emit(pc, "RuleViolation");             // off: gap 2
    await expect(pc.connect(gateway).setGpsThreshold(3)).to.be.revertedWithCustomError(pc, "AccessControlUnauthorizedAccount");
    await pc.setGpsThreshold(3);
    await expect(pc.connect(gateway).recordEvent(gap(2))).to.emit(pc, "RuleViolation").withArgs(id("B1"), 0, 2, 32); // gap 3
  });

  it("only the regulator can change thresholds", async function () {
    await expect(pc.connect(gateway).setThresholds(4, 2)).to.be.revertedWithCustomError(pc, "AccessControlUnauthorizedAccount");
    await expect(pc.setThresholds(0, 2)).to.be.revertedWith("threshold must be > 0");
  });

  it("rejects a duplicate serial at mint", async function () {
    await expect(pc.connect(gateway).mintBatch(id("B2"), id("MED_A"), actors.Manufacturer, id("SN-1"), FAR_FUTURE))
      .to.be.revertedWith("duplicate serial");
  });

  it("rejects minting by a non-manufacturer (unauthorized_manufacturer)", async function () {
    await expect(pc.connect(gateway).mintBatch(id("B3"), id("MED_A"), actors.Pharmacy, id("SN-3"), FAR_FUTURE))
      .to.be.revertedWith("not a manufacturer");
  });

  it("rejects an unregistered custodian (diversion / unauthorized transfer)", async function () {
    await pc.connect(gateway).recordEvent(ev());
    await expect(pc.connect(gateway).recordEvent(ev({ step: 1, actor: outsider.address })))
      .to.be.revertedWith("actor role not allowed for step");
  });

  it("rejects a cross-border custodian that is not an importer (diversion), accepts an importer", async function () {
    const a = stepActors();
    for (let s = 0; s < 5; s++) await pc.connect(gateway).recordEvent(ev({ step: s, actor: a[s] }));
    const foreignDist = ethers.getAddress(ethers.dataSlice(id("entity:foreign"), 12));
    const foreignImporter = ethers.getAddress(ethers.dataSlice(id("entity:importer"), 12));
    await pc.registerEntity(foreignDist, ET.Distributor, 2, true, FAR_FUTURE, false);
    await pc.registerEntity(foreignImporter, ET.Distributor, 2, true, FAR_FUTURE, true);
    await expect(pc.connect(gateway).recordEvent(ev({ step: 5, actor: foreignDist })))
      .to.be.revertedWith("cross-border custodian not importer");
    await expect(pc.connect(gateway).recordEvent(ev({ step: 5, actor: foreignImporter }))).to.not.be.reverted;
  });

  it("keeps expiry fixed: relabelling by re-minting the same serial is rejected", async function () {
    await expect(pc.connect(gateway).mintBatch(id("B1-relabel"), id("MED_A"), actors.Manufacturer, id("SN-1"), FAR_FUTURE + 1000n))
      .to.be.revertedWith("duplicate serial");
    expect((await pc.batches(id("B1"))).expiry).to.equal(FAR_FUTURE);
  });

  it("rejects skipping a lifecycle step", async function () {
    await pc.connect(gateway).recordEvent(ev());
    await expect(pc.connect(gateway).recordEvent(ev({ step: 2, actor: actors.PackagingCenter })))
      .to.be.revertedWith("bad step order");
  });

  it("rejects callers without the gateway role", async function () {
    await expect(pc.connect(outsider).recordEvent(ev())).to.be.revertedWithCustomError(pc, "AccessControlUnauthorizedAccount");
  });

  it("changes the history head when evidence changes (tamper evidence)", async function () {
    await pc.connect(gateway).recordEvent(ev({ evidenceHash: id("original") }));
    const [, , , head] = await pc.verifyBatch(id("B1"));
    const expected = ethers.keccak256(ethers.AbiCoder.defaultAbiCoder().encode(["bytes32", "bytes32"], [ethers.ZeroHash, id("original")]));
    expect(head).to.equal(expected);
    const tampered = ethers.keccak256(ethers.AbiCoder.defaultAbiCoder().encode(["bytes32", "bytes32"], [ethers.ZeroHash, id("edited")]));
    expect(head).to.not.equal(tampered);
  });
});
