// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// Experiment only: what would it cost to keep the FULL evidence record on chain,
/// compared with PharmaChain's hybrid design (one rolling hash per batch)?
/// Not used by the main system. Measured by scripts/measure_storage.js.
contract EvidenceStore {
    struct FullRecord {
        bytes32 batchId;
        uint8 leg;
        uint8 step;
        address actor;
        uint64 timestamp;
        int32 tempX100;      // temperature x100
        uint32 humidityX10;
        int64 gpsLatE6;      // -999e6 when missing
        int64 gpsLngE6;
        uint32 weightGrams;
        bool doorOpen;
        uint8 battery;
        bool qrVerified;
        bool rfidScanned;
        bool sealIntact;
        bool duplicateSerial;
        string sensorId;
    }

    mapping(bytes32 => FullRecord[]) internal records;   // full on-chain design
    mapping(bytes32 => bytes32) public historyHead;     // hybrid design

    /// Full on-chain: every field of every event is written to contract storage.
    function storeFull(FullRecord calldata r) external {
        FullRecord storage s = records[r.batchId].push();   // field by field avoids "stack too deep"
        s.batchId = r.batchId; s.leg = r.leg; s.step = r.step; s.actor = r.actor; s.timestamp = r.timestamp;
        s.tempX100 = r.tempX100; s.humidityX10 = r.humidityX10; s.gpsLatE6 = r.gpsLatE6; s.gpsLngE6 = r.gpsLngE6;
        s.weightGrams = r.weightGrams; s.doorOpen = r.doorOpen; s.battery = r.battery; s.qrVerified = r.qrVerified;
        s.rfidScanned = r.rfidScanned; s.sealIntact = r.sealIntact; s.duplicateSerial = r.duplicateSerial;
        s.sensorId = r.sensorId;
    }

    /// Hybrid: only fold the evidence hash into the batch's rolling head (what PharmaChain does).
    function foldHash(bytes32 batchId, bytes32 evidenceHash) external {
        historyHead[batchId] = keccak256(abi.encode(historyHead[batchId], evidenceHash));
    }
}
