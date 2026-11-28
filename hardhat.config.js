require("@nomicfoundation/hardhat-toolbox");
const { vars } = require("hardhat/config");

// Key stored by Hardhat on your PC (npx hardhat vars set MANTLE_PRIVATE_KEY)
const KEY = vars.has("MANTLE_PRIVATE_KEY") ? [vars.get("MANTLE_PRIVATE_KEY")] : [];

module.exports = {
  solidity: {
    version: "0.8.24",
    settings: { optimizer: { enabled: true, runs: 200 } },
    overrides: {
      // experiment contract only (17-field struct needs the IR pipeline); PharmaChain keeps the settings above
      "contracts/experiments/EvidenceStore.sol": {
        version: "0.8.24",
        settings: { optimizer: { enabled: true, runs: 200 }, viaIR: true },
      },
    },
  },
  networks: {
    hardhat: { chainId: 31337, blockGasLimit: 30_000_000 },
    mantleSepolia: {
      url: "https://rpc.sepolia.mantle.xyz",
      chainId: 5003,
      accounts: KEY,
    },
  },
    etherscan: {
    apiKey: vars.get("ETHERSCAN_API_KEY", ""),   // one free key from etherscan.io (V2 covers Mantle)
    customChains: [{
      network: "mantleSepolia",
      chainId: 5003,
      urls: {
        apiURL: "https://api.etherscan.io/v2/api",
        browserURL: "https://sepolia.mantlescan.xyz",
      },
    }],
  },
  sourcify: { enabled: false },
};