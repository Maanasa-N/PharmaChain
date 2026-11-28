// Deploy PharmaChain and apply the tuned rule settings.
// Run:  npx hardhat run scripts/deploy.js --network mantleSepolia
// This script deploys the contract, initializes demo roles, configures shipment rules,
// and records the deployed contract details for use by the rest of the application.
const fs = require("fs");
const hre = require("hardhat");

async function main() {
  // Select the first wallet configured by Hardhat; this account pays deployment gas.
  const [me] = await hre.ethers.getSigners();

  // Read network metadata and the deployer's balance for startup diagnostics.
  const net = await hre.ethers.provider.getNetwork();
  const bal = await hre.ethers.provider.getBalance(me.address);
  console.log(`Network : ${hre.network.name} (chain ${net.chainId})`);
  console.log(`Deployer: ${me.address}`);
  console.log(`Balance : ${hre.ethers.formatEther(bal)}`);

  // For the demo, use one account for both privileged roles:
  // regulator (contract administration) and gateway (shipment event submission).
  const pc = await hre.ethers.deployContract("PharmaChain", [me.address, me.address]);

  // Wait until the deployment transaction is mined before using the contract instance.
  await pc.waitForDeployment();
  const addr = await pc.getAddress();
  console.log(`\nPharmaChain deployed at: ${addr}`);

  // Apply tuned settings generated from 00_tune_rules.py.
  // setThresholds accepts a QR-alert threshold and a temperature-alert threshold.
  await (await pc.setThresholds(4, 2)).wait();

  // Store temperature tolerance in tenths of a degree Celsius.
  await (await pc.setTempTolerance(30)).wait(); // 30 represents 3.0 C.
  console.log("Rule settings: QR threshold 4, temp threshold 2, tolerance 3.0 C");

  // Save deployment details locally so the frontend or subsequent scripts can find the contract.
  fs.writeFileSync(`deployment-${hre.network.name}.json`,
    JSON.stringify({ network: hre.network.name, chainId: Number(net.chainId), address: addr,
                     deployer: me.address, time: new Date().toISOString() }, null, 2));
  console.log(`Saved deployment-${hre.network.name}.json`);
}

main().catch((e) => { console.error(e); process.exitCode = 1; });