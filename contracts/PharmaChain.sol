// SPDX-License-Identifier: MIT
// Uses Solidity compiler version > 0.8.24 and <0.9.0
pragma solidity ^0.8.24;

// Imports OpenZeppelin's role-based access control contract
import "@openzeppelin/contracts/access/AccessControl.sol"; 

// Inherits role management (DEFAULT_ADMIN_ROLE, grantRole, revokeRole, onlyRole)
contract PharmaChain is AccessControl {  
    // ------- ROLES ------------
    bytes32 public constant REGULATOR_ROLE = keccak256("REGULATOR_ROLE");
    bytes32 public constant GATEWAY_ROLE = keccak256("GATEWAY_ROLE");
    
    // Categories of supply chain participants 
    // (`None` represents an unregistered or invalid type).
    enum EntityType { None, Manufacturer, QualityLab, PackagingCenter, Warehouse, Logistics, Distributor, Pharmacy, Hospital }

   // Ordered stages within a single supply chain leg (0 = Manufacturing through 7 = Sale).
    enum Step { Manufacturing, QualityTest, Packaging, WarehouseIn, Shipment, DistributorReceipt, PharmacyReceipt, Sale }

    struct Entity {
        EntityType etype;   
        uint8 country;       
        bool licenceActive;  
        uint64 licenceExpiry;   
        bool importer;  
    }

    struct Medicine {
        bool exists;   
        int16 minTempX10;   
        int16 maxTempX10;  
    }

    struct Batch {
        bool exists;         
        bytes32 medicineId;    
        address manufacturer;  
        uint8 country;  
        uint64 expiry;  
        uint8 lastLeg;
        uint8 lastStep;    
        bool started;   
        uint32 eventCount;    
        uint32 violationCount;
        uint16 qrFailCount;    
        uint16 tempExcCount;
        uint16 gpsGapCount;   
        bytes32 historyHead;  
    }
    
    struct EventInput {
        bytes32 batchId;     
        uint8 leg;         
        uint8 step;           
        address actor;       
        uint64 timestamp;  
        int16 tempX10; 
        bool qrVerified;       
        bool sealIntact;      
        bool duplicateSerial;   
        bool gpsPresent;      
        bytes32 evidenceHash; 
    }

    // Violation bit flags (one RuleViolation event can carry multiple violations)
    // Bit 0: QR verification failure threshold reached
    // Bit 1: Tamper seal broken (!sealIntact)
    // Bit 2: Temperature excursion threshold reached
    // Bit 3: Duplicate serial number reported
    // (Bit 4 is unused: licence problems are now a soft LicenceAlert, not a violation flag)
    // Bit 5: GPS gap threshold reached (if enabled)

    uint8 public constant V_QR         = 1;
    uint8 public constant V_SEAL       = 2;
    uint8 public constant V_TEMP       = 4;
    uint8 public constant V_DUP_SERIAL = 8;
    uint8 public constant V_GPS        = 32;



    // -------STATE VARIABLES ------------
    // Maps each entity's blockchain address to its registered Entity struct
    mapping(address => Entity) public entities;
    // Maps each medicine ID to its Medicine configuration
    mapping(bytes32 => Medicine) public medicines;
    // Maps each batch ID to its current Batch state
    mapping(bytes32 => Batch) public batches;
    // Tracks serial hashes already minted to prevent reuse
    mapping(bytes32 => bool) public serialUsed;
    // Extra temperature margin (in 0.1°C) allowed beyond medicine temperature limits
    int16 public tempToleranceX10;
    // Number of failed QR scans required to trigger V_QR (default: 1)
    uint16 public qrThreshold = 1;
    // Number of temperature excursions required to trigger V_TEMP (default: 1)
    uint16 public tempThreshold = 1;
    // Number of missing-GPS events required to trigger V_GPS (0 disables the rule)
    uint16 public gpsThreshold;


    // -------------EVENTS -----------------
    // events are a built-in logging mechanism that lets a smart contract broadcast notifications to the outside world
    // Emitted when an entity is registered
    event EntityRegistered(address indexed entity, EntityType etype, uint8 country); 
    // Emitted when a batch is created
    event BatchMinted(bytes32 indexed batchId, bytes32  medicineId, address manufacturer);
    // Emitted per recorded event with updated hash chain head
    event EventRecorded(bytes32 indexed batchId, uint8 leg, uint8 step, address actor, bytes32 evidenceHash, bytes32 newHead); 
    // Emitted when one or more fraud/compliance flags are set
    event RuleViolation(bytes32 indexed batchId, uint8 leg, uint8 step, uint8 flags);
    // Soft alert: the actor's licence was inactive or expired. For the regulator to review;
    // it does not set a violation flag and does not count towards violationCount.
    event LicenceAlert(bytes32 indexed batchId, uint8 leg, uint8 step, address actor);

    // ----------------CONSTRUCTOR ----------------
    // @param regulator Address of the regulator entity that will manage roles and thresholds.
    // @param gateway Address of the gateway entity that will submit batch minting and custody events  
    constructor(address regulator, address gateway) {
        _grantRole(DEFAULT_ADMIN_ROLE, regulator);
        _grantRole(REGULATOR_ROLE, regulator); 
        _grantRole(GATEWAY_ROLE, gateway); 
    }

    // -------- REGULATOR FUNCTIONS -----------
    //_checkRole is an internal function provided by AccessControl that reverts if the caller does not have the specified role.
    // Registers a new entity with its type, country, licence status, and importer flag.
    function registerEntity(address who, EntityType etype, uint8 country, bool licenceActive, uint64 licenceExpiry,
                            bool importer)
        external onlyRole(REGULATOR_ROLE)
    {
        require(who != address(0) && etype != EntityType.None, "bad entity"); 
        entities[who] = Entity(etype, country, licenceActive, licenceExpiry, importer);
        emit EntityRegistered(who, etype, country);
    }

    function suspendEntity(address who) external onlyRole(REGULATOR_ROLE) {
        entities[who].licenceActive = false; 
    }
   
    function addMedicine(bytes32 id, int16 minTempX10, int16 maxTempX10) external onlyRole(REGULATOR_ROLE) {
        require(minTempX10 <= maxTempX10, "bad band");
        medicines[id] = Medicine(true, minTempX10, maxTempX10); 
    }

    function setTempTolerance(int16 tolX10) external onlyRole(REGULATOR_ROLE) {
        require(tolX10 >= 0, "bad tolerance");
        tempToleranceX10 = tolX10; 
    }

    function setThresholds(uint16 qrK, uint16 tempK) external onlyRole(REGULATOR_ROLE) {
        require(qrK > 0 && tempK > 0, "threshold must be > 0"); 
        qrThreshold = qrK;
        tempThreshold = tempK; 
    }

    function setGpsThreshold(uint16 k) external onlyRole(REGULATOR_ROLE) {
        gpsThreshold = k;
    }


    function mintBatch(bytes32 batchId, bytes32 medicineId, address manufacturer, bytes32 serialHash, uint64 expiry)
        external onlyRole(GATEWAY_ROLE)
    {
        require(!batches[batchId].exists, "batch exists"); 
        require(medicines[medicineId].exists, "unknown medicine"); 
        require(entities[manufacturer].etype == EntityType.Manufacturer, "not a manufacturer");
        require(!serialUsed[serialHash], "duplicate serial"); 
        serialUsed[serialHash] = true; 

        Batch storage b = batches[batchId]; 
        b.exists = true; 
        b.medicineId = medicineId; 
        b.manufacturer = manufacturer; 
        b.country = entities[manufacturer].country; 
        b.expiry = expiry;        
        emit BatchMinted(batchId, medicineId, manufacturer); 
    }

    // custody events
    // Records a custody event for a batch, enforcing lifecycle order, actor authorisation, and evidence rules.
    // @param e Struct containing event details: batchId, leg, step, actor, timestamp, tempX10, qrVerified, sealIntact, duplicateSerial, gpsPresent, evidenceHash.
    // Bits in the returned `flags` indicate any rule violations detected during processing.

    function recordEvent(EventInput calldata e) external onlyRole(GATEWAY_ROLE) returns (uint8 flags) {
        Batch storage b = batches[e.batchId]; // Loads storage reference to the target batch
        require(b.exists, "unknown batch"); // Rejects events for non-existent batches
        require(e.step <= uint8(Step.Sale), "bad step"); // Ensures `step` is within valid `Step` enum range (0..7)
        // Expired medicine may not be moved, received or sold any more
        require(e.timestamp <= b.expiry, "batch expired"); // Blocks events occurring after the batch's expiry time

        // 1. Lifecycle order: next step in the same leg, or step 0 of the next leg
        if (!b.started) {
            require(e.leg == 0 && e.step == 0, "must start with manufacturing"); // First event must be leg 0, Manufacturing (step 0)
        } else if (e.step == 0) {
            require(e.leg == b.lastLeg + 1 && b.lastStep == uint8(Step.Sale), "bad leg order"); // New leg requires prior leg finished at Sale and `leg` incremented by 1
        } else {
            require(e.leg == b.lastLeg && e.step == b.lastStep + 1, "bad step order"); // Within a leg, `leg` must match and `step` must advance by exactly 1
        }

        // 2. Authorisation: actor must be a registered entity of the right type
        Entity memory a = entities[e.actor]; // Copies actor's `Entity` record from storage to memory
        require(_roleFits(a.etype, Step(e.step)), "actor role not allowed for step"); // Checks that actor's entity type is permitted for `e.step`
        if (e.step == uint8(Step.Manufacturing)) {
            require(e.actor == b.manufacturer, "not batch manufacturer"); // Ensures manufacturing step is performed by the batch's designated manufacturer
        }
        // Jurisdiction: custody may leave the batch's country only through a licensed importer (diversion)
        require(a.country == b.country || a.importer, "cross-border custodian not importer"); // Allows same-country actors or cross-border actors flagged as importers

        // 3. Evidence rules -> flags (recorded, not reverted, so evidence is kept)
        //    Seal and duplicate serial: one occurrence is enough.
        //    QR and temperature: genuine batches also show occasional failures, so the
        //    batch is flagged only once its count reaches the tuned threshold.
        if (!e.sealIntact) flags |= V_SEAL; // Sets `V_SEAL` bit if the physical seal was not intact
        if (e.duplicateSerial) flags |= V_DUP_SERIAL; // Sets `V_DUP_SERIAL` bit if a duplicate serial was reported
        if (!e.qrVerified) {
            b.qrFailCount += 1; // Increments cumulative QR scan failure counter for this batch
            if (b.qrFailCount >= qrThreshold) flags |= V_QR; // Sets `V_QR` bit once failure count reaches `qrThreshold`
        }
        Medicine memory m = medicines[b.medicineId]; // Loads the batch's `Medicine` temperature bounds into memory
        if (e.tempX10 < m.minTempX10 - tempToleranceX10 || e.tempX10 > m.maxTempX10 + tempToleranceX10) {
            b.tempExcCount += 1; // Increments cumulative temperature excursion counter for this batch
            if (b.tempExcCount >= tempThreshold) flags |= V_TEMP; // Sets `V_TEMP` bit once excursion count reaches `tempThreshold`
        }
        if (!a.licenceActive || a.licenceExpiry < e.timestamp) emit LicenceAlert(e.batchId, e.leg, e.step, e.actor); // soft alert only, flags stay untouched
        if (!e.gpsPresent) {
            b.gpsGapCount += 1; // Increments cumulative missing-GPS counter for this batch
            if (gpsThreshold > 0 && b.gpsGapCount >= gpsThreshold) flags |= V_GPS; // Sets `V_GPS` bit if GPS rule is active and gap count reaches `gpsThreshold`
        }

        // 4. Effects: update state and hash chain
        b.started = true; // Marks batch as having started its lifecycle
        b.lastLeg = e.leg; // Updates the batch's latest leg index
        b.lastStep = e.step; // Updates the batch's latest step index
        b.eventCount += 1; // Increments total recorded event counter for the batch
        b.historyHead = keccak256(abi.encode(b.historyHead, e.evidenceHash)); // Chains prior `historyHead` with `e.evidenceHash` to form a tamper-evident log

        emit EventRecorded(e.batchId, e.leg, e.step, e.actor, e.evidenceHash, b.historyHead); // Emits event audit log with updated `historyHead`
        if (flags != 0) {
            b.violationCount += 1; // Increments batch violation counter when at least one flag is raised
            emit RuleViolation(e.batchId, e.leg, e.step, flags); // Emits bitmask of all violations triggered on this event
        }
    }

    // -- queries
   
    function verifyBatch(bytes32 batchId)
        external view returns (bool exists, uint32 eventCount, uint32 violationCount, bytes32 historyHead)
    {
        Batch storage b = batches[batchId]; // Fetches storage reference for `batchId`
        return (b.exists, b.eventCount, b.violationCount, b.historyHead); // Returns summary tuple without modifying state
    }

    //  helpers
    function _roleFits(EntityType t, Step s) internal pure returns (bool) {
        if (s == Step.Manufacturing) return t == EntityType.Manufacturer; // Only manufacturers can manufacture
        if (s == Step.QualityTest) return t == EntityType.QualityLab; // Only quality labs can run quality tests
        if (s == Step.Packaging) return t == EntityType.PackagingCenter; // Only packaging centers can package
        if (s == Step.WarehouseIn) return t == EntityType.Warehouse; // Only warehouses can record warehouse intake
        if (s == Step.Shipment) return t == EntityType.Logistics; // Only logistics entities can perform shipments
        if (s == Step.DistributorReceipt) return t == EntityType.Distributor; // Only distributors can record distributor receipt
        // pharmacy_receipt and sale: pharmacy or hospital
        return t == EntityType.Pharmacy || t == EntityType.Hospital; // Remaining steps (`PharmacyReceipt` and `Sale`) allow pharmacies or hospitals
    }
}